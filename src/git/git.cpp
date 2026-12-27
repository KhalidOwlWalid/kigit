#include "git/git.hpp"

#include "utils/platform.hpp"

#include <spdlog/spdlog.h>

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cstdlib>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <map>
#include <optional>
#include <set>
#include <sstream>
#include <stdexcept>
#include <vector>

namespace kigit::git {

namespace {

// Runs git with these arguments in `dir` (no shell involved, so nothing in
// an argument is ever interpreted).
platform::RunResult git(const std::string& dir, std::vector<std::string> args) {
    args.insert(args.begin(), {"git", "-C", dir});
    return platform::run(args); // logged there (debug)
}

std::string git(const std::string& dir, std::vector<std::string> args, bool& ok) {
    auto r = git(dir, std::move(args));
    ok = r.ok;
    return std::move(r.out);
}

std::string commit_hash(const std::string& root, const std::string& spec) {
    if (spec.empty() || spec.starts_with('-')) throw std::runtime_error("unknown revision '" + spec + "'");
    bool ok;
    std::string out = git(root, {"rev-parse", "--verify", spec + "^{commit}"}, ok);
    if (!ok || out.empty()) throw std::runtime_error("unknown revision '" + spec + "'");
    return out.substr(0, out.find_first_of("\r\n"));
}

// Splits on \x1f into exactly n fields (the last takes the rest).
std::vector<std::string> fields(const std::string& s, size_t n) {
    std::vector<std::string> out;
    size_t start = 0;
    while (out.size() + 1 < n) {
        size_t sep = s.find('\x1f', start);
        if (sep == std::string::npos) break;
        out.push_back(s.substr(start, sep - start));
        start = sep + 1;
    }
    out.push_back(s.substr(start));
    out.resize(n);
    return out;
}

std::vector<std::string> words(std::istringstream& in) {
    std::vector<std::string> out;
    for (std::string word; in >> word;) out.push_back(std::move(word));
    return out;
}

std::vector<std::string> paths_from(std::string text) {
    std::vector<std::string> paths;
    std::istringstream in(std::move(text));
    for (std::string path; std::getline(in, path, '\0');)
        if (!path.empty()) paths.push_back(std::move(path));
    return paths;
}

} // namespace

Revision resolve(const std::string& dir, const std::string& spec) {
    Revision r;
    r.spec = spec;
    if (spec == "LOCAL" || spec == "local" || spec == "WORKTREE") {
        r.local = true;
        r.short_hash = "LOCAL";
        r.subject = "Working tree (uncommitted)";
        return r;
    }
    bool ok;
    std::string info = git(dir, {"log", "-1", "--format=%H%n%h%n%ci%n%s", spec + "^{commit}", "--"}, ok);
    if (!ok || info.empty()) throw std::runtime_error("unknown revision '" + spec + "'");
    std::istringstream in(info);
    std::getline(in, r.hash);
    std::getline(in, r.short_hash);
    std::getline(in, r.date);
    std::getline(in, r.subject);
    return r;
}

std::size_t board_path_separator(const std::string& arg) {
    for (size_t i = 0; i < arg.size(); ++i) {
        if (arg.compare(i, 2, "@{") == 0) {
            i = arg.find('}', i + 2);
            if (i == std::string::npos) break;
        } else if (arg[i] == ':') {
            if (i == 1 && std::isalpha(static_cast<unsigned char>(arg[0]))) break;
            return i;
        }
    }
    return std::string::npos;
}

Revision resolve_board(const std::string& root, const std::string& spec) {
    size_t colon = board_path_separator(spec);
    if (colon == std::string::npos) return resolve(root, spec);
    std::string path = spec.substr(colon + 1);
    auto invalid = [&] {
        throw std::runtime_error("invalid board path in '" + spec +
                                 "': use a repo-relative .kicad_pcb path with forward slashes and no '..' parts");
    };
    if (!path.ends_with(".kicad_pcb") || path.starts_with('/') || path.find_first_of("\\:") != std::string::npos)
        invalid();
    std::filesystem::path rel(path);
    for (const auto& part : rel)
        if (part == "..") invalid();
    Revision rev = resolve(root, spec.substr(0, colon));
    rev.spec = spec;
    rev.board_rel = rel.lexically_normal().generic_string();
    return rev;
}

Revision from_file(const std::string& path, const std::string& label) {
    Revision r;
    r.spec = path;
    r.local = true;
    r.path = path;
    r.short_hash = label;
    r.subject = path;
    if (std::time_t t = platform::file_time(path)) {
        std::tm tm = platform::local_time(t);
        char buf[32];
        std::strftime(buf, sizeof buf, "%Y-%m-%d %H:%M:%S", &tm);
        r.date = std::string("modified ") + buf;
    }
    return r;
}

bool is_repo(const std::string& dir) {
    bool ok;
    std::string out = git(dir, {"rev-parse", "--is-inside-work-tree"}, ok);
    return ok && out.starts_with("true");
}

std::string read_file(const std::string& dir, const std::string& file, const Revision& rev) {
    if (rev.local) {
        std::string p = rev.path.empty() ? dir + "/" + file : rev.path;
        std::ifstream f(p, std::ios::binary);
        if (!f) throw std::runtime_error("cannot read " + p);
        std::ostringstream ss;
        ss << f.rdbuf();
        return ss.str();
    }
    bool ok;
    std::string text = git(dir, {"show", rev.hash + ":./" + file}, ok);
    if (!ok) throw std::runtime_error(file + " does not exist at " + rev.short_hash);
    return text;
}

std::string toplevel(const std::string& dir) {
    bool ok;
    std::string out = git(dir, {"rev-parse", "--show-toplevel"}, ok);
    while (!out.empty() && (out.back() == '\n' || out.back() == '\r')) out.pop_back();
    if (!ok || out.empty()) throw std::runtime_error(dir + " is not in a git repository");
    return out;
}

std::optional<std::string> show(const std::string& root, const std::string& rel, const Revision& rev) {
    bool ok;
    std::string text = git(root, {"cat-file", "blob", rev.hash + ":" + rel}, ok);
    if (!ok) return std::nullopt;
    return text;
}

std::vector<std::string> list_files(const std::string& root, const Revision& rev) {
    bool ok;
    std::string out = git(root, {"ls-tree", "-r", "-z", "--name-only", "--full-tree", rev.hash}, ok);
    return ok ? paths_from(std::move(out)) : std::vector<std::string>{};
}

std::map<std::string, std::string> tree_blobs(const std::string& root, const Revision& rev) {
    auto r = git(root, {"ls-tree", "-r", "-z", "--full-tree", rev.hash});
    if (!r.ok) throw std::runtime_error("could not list files at " + rev.spec);
    std::map<std::string, std::string> blobs;
    for (const auto& row : paths_from(std::move(r.out))) {
        size_t tab = row.find('\t');
        if (tab == std::string::npos) continue;
        std::istringstream header(row.substr(0, tab));
        std::string mode, type, id;
        header >> mode >> type >> id;
        if (type == "blob") blobs.emplace(row.substr(tab + 1), std::move(id));
    }
    return blobs;
}

std::vector<std::string> worktree_files(const std::string& root, const std::string& pathspec) {
    std::vector<std::string> args{"ls-files", "-z", "--cached", "--others", "--exclude-standard", "--deduplicate"};
    if (!pathspec.empty()) args.insert(args.end(), {"--", pathspec});
    auto r = git(root, std::move(args));
    if (!r.ok) throw std::runtime_error("could not list files in the working tree");
    return paths_from(std::move(r.out));
}

std::vector<std::string> hash_files(const std::string& root, const std::vector<std::string>& paths) {
    if (paths.empty()) return {};
    // Git's filters apply (line endings, LFS), so an untouched file matches its commit.
    // --stdin-paths accepts Git's double-quoted paths, including escaped newlines.
    std::string input;
    for (const auto& path : paths) {
        input += '"';
        for (char c : path) {
            if (c == '\n') input += "\\n";
            else if (c == '\r') input += "\\r";
            else {
                if (c == '"' || c == '\\') input += '\\';
                input += c;
            }
        }
        input += "\"\n";
    }
    auto r = platform::run_input({"git", "-C", root, "hash-object", "--stdin-paths"}, input, true);
    if (!r.ok) throw std::runtime_error("could not hash working tree boards: " + r.err);
    std::istringstream in(std::move(r.out));
    auto ids = words(in);
    if (ids.size() != paths.size()) throw std::runtime_error("git returned an unexpected number of board hashes");
    return ids;
}

namespace {

void append_query(std::vector<std::string>& a, const LogQuery& q) {
    a.push_back("--date-order");
    if (q.max_count > 0) a.push_back("-n" + std::to_string(q.max_count));
    if (!q.since.empty()) a.push_back("--since=" + q.since);
    if (!q.until.empty()) a.push_back("--until=" + q.until);
    a.insert(a.end(), q.revisions.begin(), q.revisions.end());
    a.push_back("--");
    a.insert(a.end(), q.paths.begin(), q.paths.end());
}

std::string run_log(const std::string& root, std::vector<std::string> args, const LogQuery& q) {
    if (q.revisions.empty()) return "";
    if (args.front() == "log") args.insert(args.begin() + 1, "--diff-merges=first-parent");
    append_query(args, q);
    auto r = git(root, std::move(args));
    if (!r.ok) throw std::runtime_error("could not read git history");
    return std::move(r.out);
}

using Graph = std::vector<std::pair<std::string, std::vector<std::string>>>;

Graph read_graph(const std::string& root, const LogQuery& q) {
    std::istringstream in(run_log(root, {"log", "--parents", "--no-patch", "--format=%H %P"}, q));
    Graph graph;
    for (std::string line; std::getline(in, line);) {
        std::istringstream row(line);
        std::string hash;
        if (row >> hash) graph.emplace_back(std::move(hash), words(row));
    }
    return graph;
}

void add_graph(const std::string& root, LogQuery q, std::vector<Commit>& commits) {
    auto matches = [&](const Graph& graph) {
        return std::equal(graph.begin(), graph.end(), commits.begin(), commits.end(),
                          [](const auto& row, const Commit& c) { return row.first == c.hash; });
    };
    Graph graph = read_graph(root, q);
    if (!matches(graph)) {
        // Parent rewriting can show extra merges. Walk the full filtered history
        // so those merges cannot consume the commit limit, and link through them.
        if (q.max_count > 0) {
            q.max_count = 0;
            graph = read_graph(root, q);
        }
        std::istringstream in(run_log(root, {"log", "--no-patch", "--format=%H"}, q));
        std::set<std::string> visible;
        for (std::string hash; in >> hash;) visible.insert(std::move(hash));
        std::map<std::string, std::vector<std::string>> hidden;
        for (auto it = graph.rbegin(); it != graph.rend(); ++it) {
            auto& [hash, parents] = *it;
            std::vector<std::string> links;
            auto add = [&](const std::string& parent) {
                if (std::find(links.begin(), links.end(), parent) == links.end()) links.push_back(parent);
            };
            for (const auto& parent : parents) {
                if (auto h = hidden.find(parent); h != hidden.end()) {
                    for (const auto& link : h->second) add(link);
                } else {
                    add(parent);
                }
            }
            if (visible.contains(hash)) parents = std::move(links);
            else hidden.emplace(hash, std::move(links));
        }
        std::erase_if(graph, [&](const auto& row) { return !visible.contains(row.first); });
        if (graph.size() > commits.size()) graph.resize(commits.size());
        if (!matches(graph)) throw std::runtime_error("git history and graph list different commits");
    }
    for (size_t i = 0; i < commits.size(); ++i) commits[i].graph = std::move(graph[i].second);
}

} // namespace

int count(const std::string& root, const LogQuery& q) {
    LogQuery all = q;
    all.max_count = 0;
    // Path-filtered history uses git log's merge handling.
    if (!all.paths.empty()) {
        auto out = run_log(root, {"log", "--no-patch", "--format=%H"}, all);
        return static_cast<int>(std::count(out.begin(), out.end(), '\n'));
    }
    std::string out = run_log(root, {"rev-list", "--count"}, all);
    return std::atoi(out.c_str());
}

std::vector<std::string> past_paths(const std::string& root, const std::string& file) {
    bool ok;
    std::string out = git(root, {"--literal-pathspecs", "log", "--follow", "--format=", "--name-only", "-z", "--", file}, ok);
    std::vector<std::string> paths;
    for (auto& path : paths_from(std::move(out)))
        if (std::find(paths.begin(), paths.end(), path) == paths.end()) paths.push_back(std::move(path));
    return paths;
}

BoardHistory board_history(const std::string& root, const std::vector<std::string>& revisions) {
    if (revisions.empty()) return {};
    std::vector<std::string> args{"log", "--topo-order", "--reverse", "--full-history", "--sparse",
                                  "--diff-merges=first-parent", "--no-renames", "--format=%x00%H %P", "--name-status", "-z"};
    args.insert(args.end(), revisions.begin(), revisions.end());
    args.insert(args.end(), {"--", "*.kicad_pcb"});
    auto r = git(root, std::move(args));
    if (!r.ok) throw std::runtime_error("could not read board paths in git history");

    // First-parent changes apply to the parent's set, including at merges.
    BoardHistory history;
    auto empty = std::make_shared<const std::set<std::string>>();
    std::istringstream in(std::move(r.out));
    in.ignore(1); // first record marker
    for (std::string header; std::getline(in, header, '\0');) {
        std::istringstream row(header);
        std::string hash, parent;
        row >> hash >> parent;
        auto before = parent.empty() ? empty : history.at(parent);
        std::shared_ptr<std::set<std::string>> paths;
        for (std::string status, path; std::getline(in, status, '\0') && !status.empty() &&
                                      std::getline(in, path, '\0');) {
            if (status.front() == '\n') status.erase(0, 1);
            if (status != "A" && status != "D") continue;
            if (!paths) paths = std::make_shared<std::set<std::string>>(*before);
            if (status == "A") paths->insert(std::move(path));
            else paths->erase(path);
        }
        history.emplace(std::move(hash), paths ? std::move(paths) : std::move(before));
    }
    return history;
}

void add_renamed_paths(const std::string& root, std::set<std::string>& paths,
                       const std::vector<std::string>& tips, const std::string& head) {
    if (tips.empty()) return;
    std::vector<std::string> args{"log", "-M", "--diff-merges=first-parent", "--diff-filter=R", "--name-status", "--format=", "-z"};
    args.insert(args.end(), tips.begin(), tips.end());
    if (!head.empty()) args.insert(args.end(), {"--not", head});
    args.insert(args.end(), {"--", "*.kicad_pcb"});
    auto r = git(root, std::move(args));
    if (!r.ok) throw std::runtime_error("could not follow board renames across refs");
    std::istringstream in(r.out);
    std::multimap<std::string, std::string> renames;
    std::string status, old_path, new_path;
    while (std::getline(in, status, '\0') && std::getline(in, old_path, '\0') && std::getline(in, new_path, '\0')) {
        renames.emplace(old_path, new_path);
        renames.emplace(new_path, old_path);
    }
    std::vector<std::string> pending(paths.begin(), paths.end());
    for (size_t i = 0; i < pending.size(); ++i) {
        auto [first, last] = renames.equal_range(pending[i]);
        for (auto it = first; it != last; ++it)
            if (paths.insert(it->second).second) pending.push_back(it->second);
    }
}

std::vector<Commit> log(const std::string& root, const LogQuery& q) {
    // An empty NUL field starts a record. File paths are NUL-separated too.
    std::istringstream in(run_log(root, {"log", "--format=%x00%H%x1f%h%x1f%ci%x1f%an%x1f%P%x1f%s%x1f%b",
                                        "--name-only", "--no-renames", "-z"}, q));
    std::vector<Commit> commits;
    in.ignore(1);
    for (std::string header; std::getline(in, header, '\0');) {
        Commit c;
        auto f = fields(header, 7);
        c.hash = std::move(f[0]), c.short_hash = std::move(f[1]), c.date = std::move(f[2]), c.author = std::move(f[3]);
        c.subject = std::move(f[5]), c.body = std::move(f[6]);
        std::istringstream parents(f[4]);
        c.parents = words(parents);
        if (!c.parents.empty()) c.parent = c.parents.front();
        while (!c.body.empty() && (c.body.back() == '\n' || c.body.back() == ' ')) c.body.pop_back();
        bool first = true;
        for (std::string path; std::getline(in, path, '\0') && !path.empty(); first = false) {
            if (first && path.front() == '\n') path.erase(0, 1);
            c.files.push_back(std::move(path));
        }
        commits.push_back(std::move(c));
    }
    if (!q.paths.empty() && !commits.empty()) add_graph(root, q, commits);
    else for (auto& c : commits) c.graph = c.parents;
    return commits;
}

Refs refs(const std::string& root) {
    auto result = git(root, {"for-each-ref", "--sort=refname",
                             "--format=%(refname)%1f%(HEAD)%1f%(symref)%1f%(objecttype)%1f%(objectname)%1f%(*objecttype)%1f%(*objectname)",
                             "refs/heads", "refs/remotes", "refs/tags"});
    if (!result.ok) throw std::runtime_error("could not list git refs");
    Refs refs;
    std::string current;
    std::istringstream in(result.out);
    for (std::string line; std::getline(in, line);) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        auto f = fields(line, 7);
        if (f[0] == "refs/remotes/origin/HEAD") refs.default_branch = f[2];
        if (f[0].starts_with("refs/remotes/") && f[0].ends_with("/HEAD")) continue;

        Ref ref;
        if (f[0].starts_with("refs/heads/")) {
            ref.kind = "branch";
            ref.current = f[1] == "*";
            if (ref.current) current = f[0];
        } else if (f[0].starts_with("refs/remotes/")) {
            ref.kind = "remote";
        } else {
            ref.kind = "tag";
        }
        if (f[3] == "commit") {
            ref.hash = f[4];
        } else if (f[5] == "commit") {
            ref.hash = f[6];
        } else {
            continue;
        }
        ref.name = f[0].substr(f[0].find('/', 5) + 1);
        ref.full = std::move(f[0]);
        refs.branches.push_back(std::move(ref));
    }
    for (const auto* name : {"refs/remotes/origin/main", "refs/remotes/origin/master", "refs/heads/main", "refs/heads/master"})
        if (refs.default_branch.empty() &&
            std::any_of(refs.branches.begin(), refs.branches.end(), [&](const Ref& ref) { return ref.full == name; }))
            refs.default_branch = name;
    if (refs.default_branch.empty()) refs.default_branch = current;
    return refs;
}

std::string merge_base(const std::string& root, const std::string& a, const std::string& b) {
    std::string left = commit_hash(root, a);
    std::string right = commit_hash(root, b);
    auto r = git(root, {"merge-base", left, right});
    if (r.code == 1) return "";
    if (!r.ok) throw std::runtime_error("could not find git merge base");
    return r.out.substr(0, r.out.find_first_of("\r\n"));
}

std::vector<std::string> changed_files(const std::string& root, const std::string& pathspec) {
    bool ok;
    std::string out = git(root, {"--literal-pathspecs", "status", "--porcelain", "-z", "-uall", "--no-renames", "--", pathspec}, ok);
    std::vector<std::string> files;
    if (!ok) return files;
    // Entries are "XY path\0".
    for (const auto& row : paths_from(std::move(out))) files.push_back(row.substr(3));
    return files;
}

std::vector<Rewritten> rewritten(const std::string& root, const std::vector<std::string>& hashes) {
    // Every commit on a branch, tag or HEAD, keyed by author email + author time.
    // One record per commit, ended by \x1e (the body may hold newlines).
    bool ok;
    std::string out = git(root, {"log", "--all", "--format=%H%x1f%h%x1f%P%x1f%ae%x1f%at%x1f%ci%x1f%an%x1f%s%x1f%b%x1e"},
                          ok);
    std::set<std::string> live;
    std::multimap<std::string, Commit> by_author;
    size_t pos = 0;
    while (ok && pos < out.size()) {
        size_t end = out.find('\x1e', pos);
        if (end == std::string::npos) end = out.size();
        std::string rec = out.substr(pos, end - pos);
        pos = end + 1;
        while (!rec.empty() && (rec.front() == '\n' || rec.front() == '\r')) rec.erase(0, 1);
        if (rec.empty()) continue;
        auto f = fields(rec, 9);
        Commit c;
        c.hash = f[0], c.short_hash = f[1], c.parent = f[2].substr(0, f[2].find(' '));
        c.date = f[5], c.author = f[6], c.subject = f[7], c.body = f[8];
        while (!c.body.empty() && (c.body.back() == '\n' || c.body.back() == ' ')) c.body.pop_back();
        live.insert(c.hash);
        by_author.emplace(f[3] + "\x1f" + f[4], std::move(c));
    }

    std::vector<Rewritten> result;
    for (const auto& h : hashes) {
        Rewritten r;
        r.hash = h;
        r.live = live.count(h) > 0;
        bool found;
        std::string who = git(root, {"log", "-1", "--format=%H%x1f%ae%x1f%at%x1f%s", h + "^{commit}", "--"}, found);
        r.exists = found && !who.empty();
        if (r.exists && !r.live) {
            auto f = fields(who.substr(0, who.find('\n')), 4);
            auto [lo, hi] = by_author.equal_range(f[1] + "\x1f" + f[2]);
            for (auto it = lo; it != hi; ++it)
                if (it->second.hash != f[0]) r.matches.push_back(it->second);
            // Author times are in seconds, so quick commits can share one; a
            // rebase keeps the subject, so those with the same one win.
            std::vector<Commit> same;
            for (const auto& c : r.matches)
                if (c.subject == f[3]) same.push_back(c);
            if (!same.empty()) r.matches = std::move(same);
        }
        result.push_back(std::move(r));
    }
    return result;
}

std::string config(const std::string& root, const std::string& key) {
    bool ok;
    std::string v = git(root, {"config", "--get", key}, ok);
    while (!v.empty() && (v.back() == '\n' || v.back() == '\r')) v.pop_back();
    return ok ? v : "";
}

bool is_ancestor(const std::string& dir, const Revision& ancestor, const Revision& descendant) {
    if (ancestor.local || descendant.local) return descendant.local && !ancestor.local;
    bool ok;
    git(dir, {"merge-base", "--is-ancestor", ancestor.hash, descendant.hash}, ok);
    return ok;
}

} // namespace kigit::git
