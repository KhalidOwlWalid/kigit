#include "commands/commands.hpp"
#include "commands/common.hpp"
#include "git/git.hpp"
#include "git/locate.hpp"

#include <spdlog/spdlog.h>

#include <nlohmann/json.hpp>

#include <algorithm>
#include <cstdio>
#include <map>
#include <set>
#include <stdexcept>

namespace kigit::cmd {

// `kigit --log`: git history as JSON, newest first, each commit flagged
// with whether it changed this project's board / schematic. The project may
// have lived in other folders before (renamed or moved), so those count too.
// With `kicad_only`, only such commits are listed, searched through the whole
// history. "local" describes the uncommitted changes in the project folder.
namespace {

const git::Ref& branch_ref(const git::Refs& refs, const std::string& name) {
    for (const auto& ref : refs.branches)
        if (ref.full == name) return ref;
    const git::Ref* found = nullptr;
    for (const auto& ref : refs.branches) {
        if (ref.name != name && ref.full.substr(5) != name) continue;
        if (found) throw std::runtime_error("ambiguous ref '" + name + "' (use the full ref name)");
        found = &ref;
    }
    if (!found) throw std::runtime_error("unknown branch or tag ref '" + name + "'");
    return *found;
}

struct Changes {
    bool pcb = false, sch = false, other_pcb = false, other_sch = false;

    nlohmann::json json() const {
        return {{"pcb", pcb}, {"sch", sch}, {"other_pcb", other_pcb}, {"other_sch", other_sch}};
    }
};

void print_log(const std::string& root, const std::string& board_rel, const Options& o) {
    const auto refs = git::refs(root);
    git::Revision head;
    try {
        head = git::resolve(root, "HEAD");
    } catch (const std::runtime_error&) {
        // An unborn branch has no HEAD commit.
    }

    git::LogQuery q = o.log_query;
    if (head.hash.empty()) q.revisions.clear();
    std::vector<std::string> tips;
    if (o.log_all && (!head.hash.empty() || !refs.branches.empty())) {
        tips = {"--branches", "--exclude=*/HEAD", "--remotes", "--tags"};
        q.revisions.insert(q.revisions.end(), tips.begin(), tips.end());
        if (refs.branches.empty()) tips.clear();
    }
    if (!o.log_branches.empty()) {
        for (const auto& name : o.log_branches) tips.push_back(branch_ref(refs, name).hash);
        q.revisions = tips;
    }

    std::set<std::string> boards{board_rel};
    if (!head.hash.empty())
        for (auto& path : git::past_paths(root, board_rel)) boards.insert(std::move(path));
    git::add_renamed_paths(root, boards, tips, head.hash);

    std::set<std::string> dirs; // every folder the project has been in
    for (const auto& b : boards) {
        std::string d = fs::path(b).parent_path().generic_string();
        dirs.insert(d.empty() ? "" : d + "/");
    }
    auto kind = [&](const std::string& f, const auto& before, const auto& after, Changes& flags) {
        if (!f.ends_with(".kicad_pcb") && !f.ends_with(".kicad_sch")) return;
        // Use the nearest folder the open board has been in.
        auto dir = std::find_if(dirs.rbegin(), dirs.rend(), [&](const auto& d) {
            return f.starts_with(d) && !is_in_skipped_dir(f.substr(d.size()));
        });
        if (dir == dirs.rend()) return;
        if (f.ends_with(".kicad_pcb")) {
            (boards.contains(f) ? flags.pcb : flags.other_pcb) = true;
            return;
        }
        std::string sibling = fs::path(f).replace_extension(".kicad_pcb").generic_string();
        auto belongs_to_other = [&](const auto& paths) {
            for (auto it = paths.lower_bound(*dir); it != paths.end() && it->starts_with(*dir); ++it) {
                if (boards.contains(*it)) continue;
                if (*it == sibling) return true;
                size_t folder = it->rfind('/');
                if (folder != std::string::npos && folder + 1 > dir->size() &&
                    f.starts_with(it->substr(0, folder + 1))) return true;
            }
            return false;
        };
        (boards.contains(sibling) || (!belongs_to_other(before) && !belongs_to_other(after)) ?
            flags.sch : flags.other_sch) = true;
    };

    if (o.log_kicad_only)
        for (const auto& d : dirs) {
            q.paths.push_back(":(glob)" + d + "**/*.kicad_pcb");
            q.paths.push_back(":(glob)" + d + "**/*.kicad_sch");
        }
    int total = git::count(root, q);
    // Older commits seed the board sets even when the list has a date or row limit.
    auto revisions = q.revisions;
    if (!head.hash.empty() && !o.log_branches.empty()) revisions.push_back(head.hash);
    auto board_history = git::board_history(root, revisions);
    const std::set<std::string> empty;
    auto board_paths = [&](const std::string& hash) -> const std::set<std::string>& {
        return hash.empty() ? empty : *board_history.at(hash);
    };

    std::map<std::string, std::vector<nlohmann::json>> refs_by_hash;
    nlohmann::json branches = nlohmann::json::array();
    for (const auto& ref : refs.branches) {
        nlohmann::json item{{"name", ref.name}, {"full", ref.full}, {"kind", ref.kind}};
        refs_by_hash[ref.hash].push_back(item);
        item["hash"] = ref.hash;
        item["current"] = ref.current;
        branches.push_back(std::move(item));
    }

    nlohmann::json commits = nlohmann::json::array();
    for (const auto& c : git::log(root, q)) {
        Changes flags;
        for (const auto& f : c.files) kind(f, board_paths(c.parent), board_paths(c.hash), flags);
        auto item = flags.json();
        item.update({{"hash", c.hash}, {"short", c.short_hash}, {"date", c.date}, {"author", c.author},
                     {"parent", c.parent}, {"parents", c.parents}, {"graph", c.graph}, {"refs", refs_by_hash[c.hash]},
                     {"subject", c.subject}, {"body", c.body}});
        commits.push_back(std::move(item));
    }

    // Uncommitted changes, ignoring tool folders like KiCad's .history backups.
    std::string here = fs::path(board_rel).parent_path().generic_string();
    const auto& head_boards = board_paths(head.hash);
    auto local_boards = head_boards;
    Changes flags;
    std::vector<std::string> changed;
    for (const auto& f : git::changed_files(root, here.empty() ? "." : here)) {
        if (is_in_skipped_dir(f)) continue;
        changed.push_back(f);
        if (f.ends_with(".kicad_pcb")) local_boards.insert(f);
    }
    for (const auto& f : changed) kind(f, head_boards, local_boards, flags);
    auto local = flags.json();
    local.update({{"dirty", !changed.empty()}, {"files", changed}});
    spdlog::info("history of {} in {}: {} of {} commit(s) listed{}, {} uncommitted file(s){}", board_rel, root,
                 commits.size(), total, o.log_kicad_only ? " (board or schematic only)" : "", changed.size(),
                 dirs.size() > 1 ? ", also in " + std::to_string(dirs.size() - 1) + " earlier folder(s)" : "");
    nlohmann::json past = nlohmann::json::array();
    for (const auto& d : dirs) past.push_back(d.empty() ? "." : d.substr(0, d.size() - 1));
    nlohmann::json out = {
        {"repo", root},
        {"board", board_rel},
        {"folders", past},
        {"total", total},
        {"commits", commits},
        {"branches", branches},
        {"default_branch", refs.default_branch},
        {"local", local},
        // HEAD and who you are in this repository (for the GUI's discussions).
        {"head", head.hash},
        {"user", nlohmann::json{{"name", git::config(root, "user.name")}, {"email", git::config(root, "user.email")}}}};
    // Git allows ref names that aren't UTF-8: one of those mustn't fail the whole list.
    std::printf("%s\n", out.dump(-1, ' ', false, nlohmann::json::error_handler_t::replace).c_str());
}

} // namespace

int run_history(const Options& o, const fs::path& project) {
    GitBoard g = git_board(project, o.board_args);
    print_log(g.root, g.rel, o);
    return 0;
}

int run_boards(const Options& o, const fs::path& project) {
    std::string root = git::toplevel(project.string());
    auto list = [&](const git::Revision& rev) {
        auto is_board = [](const std::string& path) {
            return path.ends_with(".kicad_pcb") && !is_in_skipped_dir(path);
        };
        if (!rev.local) {
            auto blobs = git::tree_blobs(root, rev);
            std::erase_if(blobs, [&](const auto& entry) { return !is_board(entry.first); });
            return blobs;
        }
        auto paths = git::worktree_files(root, "*.kicad_pcb");
        std::erase_if(paths, [&](const auto& path) {
            return !is_board(path) || !fs::is_regular_file(fs::path(root) / path);
        });
        auto ids = git::hash_files(root, paths);
        std::map<std::string, std::string> blobs;
        for (size_t i = 0; i < paths.size(); ++i) blobs.emplace(std::move(paths[i]), std::move(ids[i]));
        return blobs;
    };
    auto old_rev = git::resolve(root, o.boards[0]);
    auto new_rev = git::resolve(root, o.boards[1]);
    auto old_boards = list(old_rev);
    auto new_boards = old_rev.hash == new_rev.hash ? old_boards : list(new_rev);
    std::set<std::string> paths;
    for (const auto& [path, id] : old_boards) paths.insert(path);
    for (const auto& [path, id] : new_boards) paths.insert(path);
    auto boards = nlohmann::json::array();
    for (const auto& path : paths) {
        auto old = old_boards.find(path), now = new_boards.find(path);
        bool had = old != old_boards.end(), has = now != new_boards.end();
        const char* status = !had ? "added" : !has ? "removed" : old->second == now->second ? "same" : "changed";
        boards.push_back({{"path", path}, {"old", had}, {"new", has}, {"status", status}});
    }
    std::printf("%s\n", nlohmann::json{{"boards", boards}}.dump(-1, ' ', false, nlohmann::json::error_handler_t::replace).c_str());
    return 0;
}

int run_rewritten(const Options& o, const fs::path& project) {
    std::string root = git::toplevel(project.string());
    nlohmann::json commits = nlohmann::json::array();
    for (const auto& r : git::rewritten(root, o.rewritten)) {
        nlohmann::json matches = nlohmann::json::array();
        for (const auto& c : r.matches)
            matches.push_back({{"hash", c.hash}, {"short", c.short_hash}, {"parent", c.parent}, {"date", c.date},
                               {"author", c.author}, {"subject", c.subject}, {"body", c.body}});
        commits.push_back({{"hash", r.hash}, {"live", r.live}, {"exists", r.exists}, {"matches", matches}});
    }
    std::printf("%s\n", nlohmann::json{{"commits", commits}}.dump().c_str());
    return 0;
}

int run_merge_base(const Options& o, const fs::path& project) {
    std::string root = git::toplevel(project.string());
    std::string base = git::merge_base(root, o.merge_base[0], o.merge_base[1]);
    std::printf("%s\n", nlohmann::json{{"base", base}}.dump().c_str());
    return 0;
}

} // namespace kigit::cmd
