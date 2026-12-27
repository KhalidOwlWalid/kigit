// Thin wrapper around the git command line.
#pragma once

#include <cstddef>
#include <map>
#include <memory>
#include <optional>
#include <set>
#include <string>
#include <vector>

namespace kigit::git {

// A revision to compare. "LOCAL" means the file on disk (working tree).
struct Revision {
    std::string spec;       // what the user typed, e.g. "HEAD~1"
    bool local = false;
    std::string hash;       // full hash ("" for LOCAL)
    std::string short_hash; // "LOCAL" for the working tree
    std::string subject;    // commit message first line
    std::string date;       // commit date, ISO-ish
    std::string path;       // set in --files mode: read this file, no git involved
    std::string board_rel;  // where the board was found, from the repo root
};

// A revision that is just a file on disk (no git). `label` is shown in the viewer.
Revision from_file(const std::string& path, const std::string& label);

// True if `dir` is inside a git work tree.
bool is_repo(const std::string& dir);

// Resolves `spec` in the repository containing `dir`. Throws on failure.
Revision resolve(const std::string& dir, const std::string& spec);

// Colon in REV:PATH, or npos for a plain revision or a file path.
std::size_t board_path_separator(const std::string& arg);
// Like resolve(), with an optional exact board path in board_rel.
Revision resolve_board(const std::string& root, const std::string& spec);

// Contents of `file` (relative to `dir`) at `rev`. Throws on failure.
std::string read_file(const std::string& dir, const std::string& file, const Revision& rev);

// Absolute path of the repository root containing `dir`. Throws if none.
std::string toplevel(const std::string& dir);

// Contents of `rel` (path from the repo root) at commit `rev`, or nullopt if
// the file doesn't exist in that commit.
std::optional<std::string> show(const std::string& root, const std::string& rel, const Revision& rev);

// Every file path (from the repo root) in commit `rev`.
std::vector<std::string> list_files(const std::string& root, const Revision& rev);

// Path and blob ID for each file in a commit.
std::map<std::string, std::string> tree_blobs(const std::string& root, const Revision& rev);
// Tracked files and untracked, nonignored files, optionally under a pathspec.
std::vector<std::string> worktree_files(const std::string& root, const std::string& pathspec = "");
// Blob IDs for files on disk, in input order. Uses the bytes as stored on disk.
std::vector<std::string> hash_files(const std::string& root, const std::vector<std::string>& paths);

// A commit that touched the project, newest first.
struct Commit {
    std::string hash, short_hash, date, author, subject;
    std::string parent;             // first parent's full hash, empty at a root or shallow boundary
    std::string body;               // rest of the commit message after the subject
    std::vector<std::string> files; // changed paths (from the repo root)
    std::vector<std::string> parents, graph; // real parents and parents after path filtering
};

// Which commits log() returns.
struct LogQuery {
    std::vector<std::string> paths; // only commits touching these (git pathspecs); empty = all
    int max_count = 0;              // 0 = no limit
    std::string since, until;       // dates git understands ("2025-01-31", "2 weeks ago"); "" = open
    std::vector<std::string> revisions{"HEAD"}; // git revision arguments; empty = no commits
};

// Commits in the selected histories, in date order.
std::vector<Commit> log(const std::string& root, const LogQuery& q);

// How many commits log() would return without max_count.
int count(const std::string& root, const LogQuery& q);

struct Ref {
    std::string name, full, kind, hash;
    bool current = false;
};

struct Refs {
    std::vector<Ref> branches;
    std::string default_branch;
};

// Branches, remote branches and tags that point to commits.
Refs refs(const std::string& root);

// Every path `file` has had in HEAD's history, following renames (newest first).
std::vector<std::string> past_paths(const std::string& root, const std::string& file);

// Follow board renames in the selected histories beyond HEAD.
void add_renamed_paths(const std::string& root, std::set<std::string>& paths,
                       const std::vector<std::string>& tips, const std::string& head);

// Board paths at each commit in the selected histories. Unchanged sets are shared.
using BoardHistory = std::map<std::string, std::shared_ptr<const std::set<std::string>>>;
BoardHistory board_history(const std::string& root, const std::vector<std::string>& revisions);

// The common ancestor of two revisions, or "" for unrelated histories.
std::string merge_base(const std::string& root, const std::string& a, const std::string& b);

// Uncommitted changed/untracked paths under `pathspec`.
std::vector<std::string> changed_files(const std::string& root, const std::string& pathspec);

// A commit that may have been rewritten (rebase, amend, squash). `live` if
// it's still on a branch, tag or HEAD; `exists` if git still has it at all.
// `matches`: live commits with the same author and author date, which rebase,
// amend and cherry-pick keep, so likely the rewritten one.
struct Rewritten {
    std::string hash;
    bool live = false, exists = false;
    std::vector<Commit> matches; // hash, short_hash, parent, date, author, subject, body
};

// For each hash given, whether it's still live and where it may have gone.
std::vector<Rewritten> rewritten(const std::string& root, const std::vector<std::string>& hashes);

// A git setting as git sees it in that repository ("" if unset), e.g. user.name.
std::string config(const std::string& root, const std::string& key);

// True if commit `ancestor` is an ancestor of `descendant`.
bool is_ancestor(const std::string& dir, const Revision& ancestor, const Revision& descendant);

} // namespace kigit::git
