// End-to-end tests: the real kigit binary on the fixture repo.
#include "helpers.hpp"
#include "utils/platform.hpp"

#include <doctest/doctest.h>
#include <nlohmann/json.hpp>

#include <algorithm>
#include <fstream>
#include <set>

using namespace kigit::test;
using nlohmann::json;

namespace {

json parse(const RunResult& r) {
    INFO("stderr: " << r.err);
    REQUIRE(r.code == 0);
    return json::parse(r.out);
}

std::string fixture_git(const TempDir& tmp, std::vector<std::string> args) {
    args.insert(args.begin(), {"git", "-C", tmp.path().string()});
    auto r = kigit::platform::run(args, true);
    REQUIRE_MESSAGE(r.ok, r.err);
    return r.out.substr(0, r.out.find_first_of("\r\n"));
}

} // namespace

TEST_SUITE("cli") {

TEST_CASE("--version and --help") {
    CHECK(run_kigit("--version").out.rfind("kigit ", 0) == 0);
    RunResult help = run_kigit("--help");
    CHECK(help.code == 0);
    CHECK(help.out.find("--kicad-only") != std::string::npos);
    CHECK(help.out.find("--all") != std::string::npos);
    CHECK(help.out.find("--branch REF") != std::string::npos);
    CHECK(help.out.find("--merge-base A B") != std::string::npos);
    CHECK(help.out.find("--boards OLD NEW") != std::string::npos);
    CHECK(help.out.find("REV:PATH") != std::string::npos);
}

TEST_CASE("--projects finds the project up to --depth levels down") {
    TempDir tmp;
    make_fixture_repo(tmp / "repo");
    json found = parse(run_kigit("--projects -C " + quote(tmp.path().string())));
    REQUIRE(found["projects"].size() == 1);
    const json& p = found["projects"][0];
    CHECK(p["name"] == "demo");
    CHECK(p["level"] == 2);
    CHECK(p["pcb"] == true);
    CHECK(p["git"] == true);
    CHECK(parse(run_kigit("--projects --depth 1 -C " + quote(tmp.path().string())))["projects"].empty());

    // Not in git: found, but flagged.
    write_text(tmp / "loose/x.kicad_pro", "{}");
    write_text(tmp / "loose/x.kicad_pcb", "(kicad_pcb)");
    json loose = parse(run_kigit("--projects -C " + quote((tmp / "loose").string())));
    REQUIRE(loose["projects"].size() == 1);
    CHECK(loose["projects"][0]["git"] == false);
}

TEST_CASE("--log: HEAD's commits, filters and the renamed folder") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    std::string board = quote((tmp / "board/demo.kicad_pcb").string());

    json log = parse(run_kigit("--log -C " + board));
    REQUIRE(log["commits"].size() == 4);
    CHECK(log["total"] == 4);
    CHECK(log["local"]["dirty"] == false);
    auto folders = log["folders"].get<std::vector<std::string>>();
    CHECK(std::find(folders.begin(), folders.end(), "hw") != folders.end()); // followed the rename
    // Newest first: move, v2, docs, v1. Only "docs only" didn't touch the board.
    CHECK(log["commits"][2]["subject"] == "docs only");
    CHECK(log["commits"][2]["pcb"] == false);
    CHECK(log["commits"][3]["pcb"] == true); // v1, in the old hw/ folder
    CHECK(log["commits"][3]["sch"] == true);
    CHECK(log["commits"][0]["other_pcb"] == false);
    CHECK(log["commits"][0]["other_sch"] == false);
    CHECK(log["commits"][0]["parent"] == log["commits"][1]["hash"]);
    CHECK(log["commits"][0]["parents"] == json::array({log["commits"][1]["hash"]}));
    CHECK(log["commits"][0]["graph"] == log["commits"][0]["parents"]);
    CHECK(log["commits"][3]["parent"] == "");
    CHECK(log["commits"][3]["parents"] == json::array());
    CHECK(log["commits"][3]["graph"] == json::array());
    CHECK(log["user"]["name"] == "kigit tests"); // from the repo's git config
    CHECK(log["head"] == log["commits"][0]["hash"]);

    json kicad = parse(run_kigit("--log --kicad-only --max 0 -C " + board));
    REQUIRE(kicad["commits"].size() == 3);
    CHECK(kicad["total"] == 3);
    CHECK(kicad["commits"][1]["parent"] == log["commits"][2]["hash"]);
    CHECK(kicad["commits"][1]["parents"] == json::array({log["commits"][2]["hash"]}));
    CHECK(kicad["commits"][1]["graph"] == json::array({log["commits"][3]["hash"]}));

    json limited = parse(run_kigit("--log --max 2 -C " + board));
    CHECK(limited["commits"].size() == 2);
    CHECK(limited["total"] == 4);

    // A bare date is the whole day (the v2 commit is at 12:00 that day).
    json day = parse(run_kigit("--log --since 2025-03-01 --until 2025-03-01 -C " + board));
    REQUIRE(day["commits"].size() == 1);
    CHECK(day["commits"][0]["subject"] == "v2: add C1, move R2, widen a track");

    write_text(tmp / "board/demo.kicad_pcb", read_text(tmp / "board/demo.kicad_pcb") + "\n");
    json dirty = parse(run_kigit("--log -C " + board));
    CHECK(dirty["local"]["dirty"] == true);
    CHECK(dirty["local"]["pcb"] == true);
}

TEST_CASE("--log flags open and other boards and their schematics") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    auto commit = [&](const std::string& subject) {
        fixture_git(tmp, {"add", "-A"});
        fixture_git(tmp, {"commit", "-qm", subject});
    };
    auto flags = [](const json& c, bool pcb, bool sch, bool other_pcb, bool other_sch) {
        CAPTURE(c);
        CHECK(c["pcb"] == pcb);
        CHECK(c["sch"] == sch);
        CHECK(c["other_pcb"] == other_pcb);
        CHECK(c["other_sch"] == other_sch);
    };

    write_text(tmp / "board/study/sub/sheet.kicad_sch", "open sheet\n");
    commit("open sheet");
    write_text(tmp / "board/study/run.kicad_pcb", "nested board\n");
    write_text(tmp / "board/alternate.kicad_pcb", "alternate board\n");
    commit("other boards");
    write_text(tmp / "board/study/sub/sheet.kicad_sch", "nested sheet\n");
    write_text(tmp / "board/study/run.kicad_pcb", "nested board changed\n");
    commit("nested changes");
    write_text(tmp / "board/alternate.kicad_pcb", "alternate board changed\n");
    write_text(tmp / "board/alternate.kicad_sch", "alternate schematic\n");
    commit("same folder changes");
    write_text(tmp / "board/demo.kicad_sch", "open schematic\n");
    write_text(tmp / "board/study/sub/sheet.kicad_sch", "nested sheet changed\n");
    commit("both schematics");

    std::string cmd = "--log --no-log -C " + quote((tmp / "board/demo.kicad_pcb").string());
    auto log = parse(run_kigit(cmd + " --kicad-only --max 5"));
    REQUIRE(log["commits"].size() == 5);
    CHECK(log["total"] == 8);
    flags(log["commits"][0], false, true, false, true);
    flags(log["commits"][1], false, false, true, true);
    flags(log["commits"][2], false, false, true, true);
    flags(log["commits"][3], false, false, true, false);
    flags(log["commits"][4], false, true, false, false);

    write_text(tmp / "board/alternate.kicad_sch", "local change\n");
    write_text(tmp / "board/new/deeper/new.kicad_pcb", "untracked board\n");
    write_text(tmp / "board/new/deeper/sub/sheet.kicad_sch", "untracked sheet\n");
    write_text(tmp / "board/.history/demo.kicad_sch", "skipped\n");
    auto local = parse(run_kigit(cmd + " --max 1"))["local"];
    REQUIRE(local["files"].size() == 3);
    flags(local, false, false, true, true);
}

TEST_CASE("--log --all and --branch walk branches, remote branches and tags") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    const std::string dir = " --no-log -C " + quote(tmp.path().string());
    const std::string main = fixture_git(tmp, {"rev-parse", "HEAD"});
    fixture_git(tmp, {"checkout", "-q", "-b", "redesign", "HEAD~1"});
    fixture_git(tmp, {"mv", "hw", "prototype"});
    fixture_git(tmp, {"commit", "-qm", "move to prototype"});
    fixture_git(tmp, {"mv", "prototype", "redesign"});
    fixture_git(tmp, {"commit", "-qm", "move the branch board"});
    const std::string branch = fixture_git(tmp, {"rev-parse", "HEAD"});
    fixture_git(tmp, {"checkout", "-q", "main"});
    const std::string remote = fixture_git(tmp, {"commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "remote"});
    fixture_git(tmp, {"update-ref", "refs/remotes/origin/trunk", remote});
    const std::string release = fixture_git(tmp, {"commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "release"});
    fixture_git(tmp, {"tag", "-am", "Annotated release", "release", release});
    fixture_git(tmp, {"tag", "-am", "Nested release", "nested", "release"});
    fixture_git(tmp, {"tag", "readme", "HEAD:README.md"});
    const std::string priv = fixture_git(tmp, {"commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "private"});
    fixture_git(tmp, {"update-ref", "refs/private/x", priv});
    fixture_git(tmp, {"symbolic-ref", "refs/remotes/mirror/HEAD", "refs/private/x"});
    write_text(tmp / "README.md", "stash this\n");
    fixture_git(tmp, {"stash", "push", "-qm", "hidden"});
    const std::string stash = fixture_git(tmp, {"rev-parse", "refs/stash"});

    auto hashes = [](const json& log) {
        std::set<std::string> result;
        for (const auto& c : log["commits"]) result.insert(c["hash"].get<std::string>());
        return result;
    };
    json normal = parse(run_kigit("--log" + dir));
    CHECK(normal["total"] == 4);
    CHECK_FALSE(hashes(normal).contains(branch));
    CHECK(normal["default_branch"] == "refs/heads/main");
    CHECK(normal["branches"].size() == 4);

    fixture_git(tmp, {"symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk"});
    json all = parse(run_kigit("--log --all" + dir));
    auto walked = hashes(all);
    CHECK(all["total"] == 8);
    CHECK(walked.size() == 8);
    CHECK(walked.contains(branch));
    CHECK(walked.contains(remote));
    CHECK(walked.contains(release));
    CHECK_FALSE(walked.contains(priv));
    CHECK_FALSE(walked.contains(stash));
    CHECK(all["default_branch"] == "refs/remotes/origin/trunk");

    const json main_ref{{"name", "main"}, {"full", "refs/heads/main"}, {"kind", "branch"}};
    const json remote_ref{{"name", "origin/trunk"}, {"full", "refs/remotes/origin/trunk"}, {"kind", "remote"}};
    const json tag_ref{{"name", "release"}, {"full", "refs/tags/release"}, {"kind", "tag"}};
    for (const auto& c : all["commits"]) {
        if (c["hash"] == main) CHECK(c["refs"] == json::array({main_ref}));
        if (c["hash"] == remote) CHECK(c["refs"] == json::array({remote_ref}));
        if (c["hash"] == release) CHECK(c["refs"] == json::array({tag_ref}));
    }
    REQUIRE(all["branches"].size() == 4);
    json main_branch = main_ref;
    main_branch["hash"] = main;
    main_branch["current"] = true;
    CHECK(all["branches"][0] == main_branch);
    for (const auto& ref : all["branches"]) {
        CHECK(ref["current"] == (ref["hash"] == main));
        if (ref["kind"] == "tag") CHECK(ref["hash"] == release);
    }

    json only = parse(run_kigit("--log --branch redesign" + dir));
    CHECK(only["total"] == 5);
    CHECK(hashes(only).contains(branch));
    CHECK_FALSE(hashes(only).contains(main));
    CHECK_FALSE(hashes(only).contains(remote));
    CHECK(only["branches"] == all["branches"]);
    json many = parse(run_kigit("--log --branch refs/heads/redesign --branch origin/trunk --branch refs/tags/release --max 1" + dir));
    CHECK(many["total"] == 8);
    CHECK(many["commits"].size() == 1);

    json kicad = parse(run_kigit("--log --branch redesign --kicad-only" + dir));
    REQUIRE(kicad["commits"].size() == 4);
    CHECK(kicad["folders"] == json::array({"board", "hw", "prototype", "redesign"}));
    CHECK(kicad["commits"][0]["hash"] == branch);
    CHECK(kicad["commits"][0]["pcb"] == true);
    CHECK(kicad["commits"][0]["sch"] == true);

    const std::string detached = fixture_git(tmp, {"commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "detached"});
    fixture_git(tmp, {"checkout", "-q", "--detach", detached});
    json detached_log = parse(run_kigit("--log --all" + dir));
    CHECK(detached_log["head"] == detached);
    CHECK(detached_log["total"] == 9);
    CHECK(hashes(detached_log).contains(detached));
    for (const auto& ref : detached_log["branches"]) CHECK(ref["current"] == false);

    fixture_git(tmp, {"update-ref", "refs/remotes/origin/main", remote});
    fixture_git(tmp, {"update-ref", "refs/remotes/origin/master", remote});
    CHECK(parse(run_kigit("--log" + dir))["default_branch"] == "refs/remotes/origin/trunk");
    fixture_git(tmp, {"symbolic-ref", "--delete", "refs/remotes/origin/HEAD"});
    CHECK(parse(run_kigit("--log" + dir))["default_branch"] == "refs/remotes/origin/main");
    fixture_git(tmp, {"symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/missing"});
    CHECK(parse(run_kigit("--log" + dir))["default_branch"] == "refs/remotes/origin/main");
    fixture_git(tmp, {"update-ref", "-d", "refs/remotes/origin/main"});
    CHECK(parse(run_kigit("--log" + dir))["default_branch"] == "refs/remotes/origin/master");
    fixture_git(tmp, {"update-ref", "-d", "refs/remotes/origin/master"});
    CHECK(parse(run_kigit("--log" + dir))["default_branch"] == "refs/heads/main");
    fixture_git(tmp, {"branch", "master", main});
    fixture_git(tmp, {"branch", "-d", "main"});
    CHECK(parse(run_kigit("--log" + dir))["default_branch"] == "refs/heads/master");
    fixture_git(tmp, {"branch", "-d", "master"});
    CHECK(parse(run_kigit("--log" + dir))["default_branch"] == "");
    fixture_git(tmp, {"checkout", "-q", "redesign"});
    CHECK(parse(run_kigit("--log" + dir))["default_branch"] == "refs/heads/redesign");
}

TEST_CASE("--log --all runs no more git commands with 60 extra branches than with two") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    auto add_branches = [&](int first, int last) {
        for (int i = first; i <= last; ++i) {
            std::string name = "topic-" + std::to_string(i);
            auto hash = fixture_git(tmp, {"commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", name});
            fixture_git(tmp, {"update-ref", "refs/heads/" + name, hash});
        }
    };
    TempDir logs;
    auto git_commands = [&](int branches) {
        auto file = logs / (std::to_string(branches) + ".log");
        auto out = parse(run_kigit("--log --all --log-level debug --log-file " + quote(file.string()) +
                                   " -C " + quote(tmp.path().string())));
        CHECK(out["total"] == branches + 4);
        CHECK(out["branches"].size() == static_cast<size_t>(branches + 1));
        auto session = read_text(file);
        int count = 0;
        for (size_t pos = 0; (pos = session.find("[debug] $ git -C ", pos)) != std::string::npos; ++pos) ++count;
        return count;
    };
    add_branches(1, 2);
    int two = git_commands(2);
    REQUIRE(two > 0);
    add_branches(3, 60);
    CHECK(git_commands(60) <= two);
}

TEST_CASE("--log keeps real merge parents and links across hidden merges") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    const std::string dir = " --no-log -C " + quote(tmp.path().string());
    const fs::path board = tmp / "board/demo.kicad_pcb";
    const std::string original = fixture_git(tmp, {"rev-parse", "HEAD"});
    write_text(board, read_text(board) + "\n");
    fixture_git(tmp, {"commit", "-qam", "first board edit"});
    const std::string first = fixture_git(tmp, {"rev-parse", "HEAD"});
    const std::string side = fixture_git(tmp, {"commit-tree", "HEAD^{tree}", "-p", original, "-m", "side board edit"});
    fixture_git(tmp, {"branch", "side", side});
    const std::string merge = fixture_git(tmp, {"commit-tree", "HEAD^{tree}", "-p", first, "-p", side, "-m", "merge"});
    fixture_git(tmp, {"update-ref", "refs/heads/main", merge});
    write_text(board, read_text(board) + "\n");
    fixture_git(tmp, {"commit", "-qam", "another board edit"});

    json all = parse(run_kigit("--log" + dir));
    REQUIRE(all["commits"].size() == 8);
    CHECK(all["commits"][1]["hash"] == merge);
    CHECK(all["commits"][1]["parent"] == first);
    CHECK(all["commits"][1]["parents"] == json::array({first, side}));
    CHECK(all["commits"][1]["graph"] == json::array({first, side}));

    json kicad = parse(run_kigit("--log --kicad-only --max 2" + dir));
    REQUIRE(kicad["commits"].size() == 2);
    CHECK(kicad["total"] == 6);
    CHECK(kicad["commits"][0]["parent"] == merge);
    CHECK(kicad["commits"][0]["graph"] == json::array({first, side}));
}

TEST_CASE("--log uses date order, keeping a backdated child ahead of its parent") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    const std::string dir = " --no-log -C " + quote(tmp.path().string());
    const std::string parent = fixture_git(tmp, {"rev-parse", "HEAD"});
    kigit::platform::set_env("GIT_COMMITTER_DATE", "2025-02-15T12:00:00");
    fixture_git(tmp, {"commit", "-q", "--allow-empty", "-m", "backdated child"});
    const std::string child = fixture_git(tmp, {"rev-parse", "HEAD"});
    kigit::platform::set_env("GIT_COMMITTER_DATE", "2025-04-15T12:00:00");
    const std::string newer = fixture_git(tmp, {"commit-tree", "HEAD^{tree}", "-p", parent, "-m", "newer tip"});
    fixture_git(tmp, {"branch", "other", newer});

    json log = parse(run_kigit("--log --all" + dir));
    REQUIRE(log["commits"].size() == 6);
    CHECK(log["commits"][0]["hash"] == newer);
    CHECK(log["commits"][1]["hash"] == child);
    CHECK(log["commits"][2]["hash"] == parent);
}

TEST_CASE("--merge-base finds the common ancestor of diverged branches") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    const std::string dir = " --no-log -C " + quote(tmp.path().string());
    const std::string fork = fixture_git(tmp, {"rev-parse", "HEAD~1"});
    const std::string side = fixture_git(tmp, {"commit-tree", "HEAD~1^{tree}", "-p", fork, "-m", "side"});
    fixture_git(tmp, {"branch", "side", side});
    const std::string orphan = fixture_git(tmp, {"commit-tree", "HEAD^{tree}", "-m", "unrelated"});
    fixture_git(tmp, {"branch", "unrelated", orphan});
    CHECK(parse(run_kigit("--merge-base main refs/heads/side" + dir))["base"] == fork);
    CHECK(parse(run_kigit("--merge-base main unrelated" + dir))["base"] == "");
    for (const auto& command : {"--merge-base missing main", "--merge-base main missing"}) {
        RunResult bad = run_kigit(command + dir);
        CHECK(bad.code != 0);
        CHECK(bad.out.empty());
        CHECK(bad.err.find("unknown revision 'missing'") != std::string::npos);
    }
}

TEST_CASE("--log --branch follows a board that a merge commit renamed") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    const std::string head = fixture_git(tmp, {"rev-parse", "HEAD"});
    const std::string other = fixture_git(tmp, {"commit-tree", "HEAD^{tree}", "-p", head, "-m", "other"});
    fixture_git(tmp, {"mv", "board", "proto"});
    const std::string moved = fixture_git(tmp, {"write-tree"});
    const std::string merge = fixture_git(tmp, {"commit-tree", moved, "-p", head, "-p", other, "-m", "merge and move"});
    write_text(tmp / "proto/demo.kicad_pcb", "(kicad_pcb)");
    fixture_git(tmp, {"add", "-A"});
    const std::string edited = fixture_git(tmp, {"write-tree"});
    const std::string edit = fixture_git(tmp, {"commit-tree", edited, "-p", merge, "-m", "edit it there"});
    fixture_git(tmp, {"branch", "side", edit});
    fixture_git(tmp, {"reset", "-q", "--hard", head});

    json log = parse(run_kigit("--log --branch side --kicad-only --no-log -C " + quote((tmp / "board").string())));
    CHECK(log["commits"][0]["hash"] == edit);
    CHECK(log["commits"][0]["pcb"] == true);
}

TEST_CASE("--boards: a board checked out with Windows line endings is the same board") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    fixture_git(tmp, {"config", "core.autocrlf", "true"});
    fs::remove(tmp / "board/demo.kicad_pcb");
    fixture_git(tmp, {"checkout", "-q", "--", "board/demo.kicad_pcb"});
    json out = parse(run_kigit("--boards HEAD LOCAL --no-log -C " + quote(tmp.path().string())));
    REQUIRE(out["boards"].size() == 1);
    CHECK(out["boards"][0]["status"] == "same");
}

TEST_CASE("--log copes with a branch name that isn't UTF-8") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    // Written straight into packed-refs: not every file system takes such a file name.
    write_text(tmp / ".git/packed-refs", fixture_git(tmp, {"rev-parse", "HEAD"}) + " refs/heads/topic/\xff\n");
    json log = parse(run_kigit("--log --no-log -C " + quote(tmp.path().string())));
    CHECK(log["commits"].size() == 4);
    CHECK(log["branches"].size() == 2);
}

TEST_CASE("--log reports bad refs and conflicting range options") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    const std::string dir = " --no-log -C " + quote(tmp.path().string());
    RunResult unknown = run_kigit("--log --branch HEAD~1" + dir);
    CHECK(unknown.code != 0);
    CHECK(unknown.out.empty());
    CHECK(unknown.err.find("unknown branch or tag ref 'HEAD~1'") != std::string::npos);
    RunResult dash = run_kigit("--log --branch --remotes" + dir);
    CHECK(dash.code != 0);
    CHECK(dash.out.empty());
    CHECK(dash.err.find("invalid branch or tag ref '--remotes'") != std::string::npos);
    RunResult both = run_kigit("--log --branch main --all" + dir);
    CHECK(both.code == 2);
    CHECK(both.out.empty());
    CHECK(both.err.find("--all and --branch cannot be combined") != std::string::npos);
}

TEST_CASE("kigit bom: the working tree, a commit, CSV and JSON") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    std::string board = quote((tmp / "board/demo.kicad_pcb").string());

    RunResult table = run_kigit("bom --no-log -C " + board);
    REQUIRE(table.code == 0);
    CHECK(table.out.find("R1 R3 R5") != std::string::npos);
    CHECK(table.out.find("4 lines, 6 parts") != std::string::npos);

    json j = parse(run_kigit("bom --no-log --json HEAD -C " + board));
    CHECK(j["meta"]["rev"]["local"] == false);
    CHECK(j["summary"]["parts"] == 6);
    CHECK(j["lines"][0]["links"]["digikey"].get<std::string>().starts_with("https://www.digikey.com/"));

    RunResult csv = run_kigit("bom --no-log --csv -C " + board);
    CHECK(csv.out.starts_with("Qty,References,Value,"));
    CHECK(csv.err.empty()); // stdout has the data, nothing else goes there

    // Outside git: the files on disk, but no revisions.
    TempDir elsewhere; // not inside the fixture repo
    fs::path loose = elsewhere / "loose";
    fs::create_directories(loose);
    fs::copy_file(fixture("v1/demo.kicad_sch"), loose / "demo.kicad_sch");
    CHECK(run_kigit("bom --no-log " + quote((loose / "demo.kicad_sch").string())).code == 0);
    RunResult no_git = run_kigit("bom --no-log HEAD " + quote((loose / "demo.kicad_sch").string()));
    CHECK(no_git.code == 1);
    CHECK(no_git.err.find("not in a git repository") != std::string::npos);
    CHECK(run_kigit("bom --nope").code == 2);
}

#ifndef _WIN32
TEST_CASE("kigit bom --lookup: Mouser through curl, the key on stdin only, answers kept") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    std::string board = quote((tmp / "board/demo.kicad_pcb").string());
    fs::path bin = tmp / "bin";
    fs::create_directories(bin);
    // A stand-in curl: notes its arguments and the config it was given, and
    // answers with a recorded Mouser reply.
    json part = {{"MouserPartNumber", "603-RC0603FR-071KL"}, {"ManufacturerPartNumber", "RC0603FR-071KL"},
                 {"Manufacturer", "YAGEO"}, {"Description", "Thick Film Resistors - SMD 1K OHM 1% 0603"},
                 {"AvailabilityInStock", "5000"}, {"Min", "1"}, {"Mult", "1"},
                 {"PriceBreaks", {{{"Quantity", 1}, {"Price", "$0.10"}, {"Currency", "USD"}}}}};
    write_text(bin / "reply.json", json{{"Errors", json::array()}, {"SearchResults", {{"Parts", {part}}}}}.dump());
    fs::path curl = bin / "curl";
    std::ofstream(curl) << "#!/bin/sh\n"
                           "echo \"$*\" >> \"" << (bin / "args.log").string() << "\"\n"
                           "cat >> \"" << (bin / "config.txt").string() << "\"\n"
                           "cat \"" << (bin / "reply.json").string() << "\"\n"
                           "printf '\\n200'\n";
    fs::permissions(curl, fs::perms::owner_all);
    kigit::platform::set_env("KIGIT_CURL", curl.string());
    kigit::platform::set_env("XDG_STATE_HOME", (tmp / "state").string());
    kigit::platform::set_env("KIGIT_LOOKUP_PACE_MS", "0");
    kigit::platform::set_env("KIGIT_MOUSER_API_KEY", "");
    kigit::platform::set_env("KIGIT_LOG_DIR", ""); // else the keys go in the folder above it
    kigit::platform::set_env("KIGIT_KEYRING", "off");  // the file (the keyring's test is below)
    kigit::platform::set_env("KIGIT_LCSC", "off");     // no downloads from jlcparts in tests

    // No key yet: every line skipped, and why.
    RunResult none = run_kigit("bom --no-log --lookup --json -C " + board);
    json j = parse(none);
    CHECK(j["lines"][0]["sites"]["mouser"]["status"] == "skipped");
    CHECK(none.err.find("--set-key mouser") != std::string::npos);

    CHECK(parse(run_kigit("bom --no-log --keys"))["mouser"]["set"] == false);
    RunResult set = run("printf 'MY-KEY\\n' | " + quote(KIGIT_BIN) + " bom --no-log --set-key mouser");
    REQUIRE(set.code == 0);
    fs::path keys = tmp / "state/kigit/parts-keys.json";
    CHECK(json::parse(read_text(keys))["mouser"] == "MY-KEY");
    json status = parse(run_kigit("bom --no-log --keys"));
    CHECK(status["mouser"]["set"] == true);
    CHECK(status.dump().find("MY-KEY") == std::string::npos);
    CHECK((fs::status(keys).permissions() & (fs::perms::group_all | fs::perms::others_all)) == fs::perms::none);

    RunResult looked = run_kigit("bom --no-log --lookup --json --boards 10 -C " + board);
    j = parse(looked);
    CHECK(j["summary"]["boards"] == 10);
    CHECK(j["lines"][1]["need"] == 30); // R1 R3 R5 for 10 boards
    CHECK(j["lines"][0]["sites"]["mouser"]["status"] == "choose");
    CHECK(j["lines"][0]["sites"]["mouser"]["candidates"][0]["sku"] == "603-RC0603FR-071KL");
    CHECK(read_text(bin / "config.txt").find("apiKey=MY-KEY") != std::string::npos);
    std::string args = read_text(bin / "args.log");
    CHECK(args.find("MY-KEY") == std::string::npos); // never on a command line
    CHECK(args.find("-K -") != std::string::npos);
    size_t calls = std::count(args.begin(), args.end(), '\n');
    CHECK(calls == 4); // one per line

    // Again: from the cache. --refresh asks again.
    run_kigit("bom --no-log --lookup -C " + board);
    args = read_text(bin / "args.log");
    CHECK(static_cast<size_t>(std::count(args.begin(), args.end(), '\n')) == calls);
    RunResult table = run_kigit("bom --no-log --lookup --refresh -C " + board);
    CHECK(table.code == 0);
    CHECK(table.out.find("choose (1 options)") != std::string::npos);
    args = read_text(bin / "args.log");
    CHECK(static_cast<size_t>(std::count(args.begin(), args.end(), '\n')) == 2 * calls);

    CHECK(run_kigit("bom --no-log --lookup --boards 0 -C " + board).code == 2);

    // Digi-Key: client ID, secret and locale, one per line on stdin.
    std::string set_dk = "printf 'DK-ID\\nDK-SECRET\\nUK GBP\\n' | " + quote(KIGIT_BIN) + " bom --no-log --set-key digikey";
    REQUIRE(run(set_dk).code == 0);
    json dk = json::parse(read_text(keys))["digikey"];
    CHECK(dk["client_id"] == "DK-ID");
    CHECK(dk["client_secret"] == "DK-SECRET");
    CHECK(dk["currency"] == "GBP");
    status = parse(run_kigit("bom --no-log --keys"));
    CHECK(status["digikey"]["set"] == true);
    CHECK(status["digikey"]["site"] == "UK");
    CHECK(status.dump().find("DK-SECRET") == std::string::npos);
    CHECK(run("printf 'DK-ID\\n' | " + quote(KIGIT_BIN) + " bom --no-log --set-key digikey").code == 1); // no secret
    REQUIRE(run("printf '\\n' | " + quote(KIGIT_BIN) + " bom --no-log --set-key digikey").code == 0);    // removed
    CHECK(parse(run_kigit("bom --no-log --keys"))["digikey"]["set"] == false);
    CHECK(json::parse(read_text(keys))["mouser"] == "MY-KEY"); // the other key stays
    for (const char* v : {"KIGIT_CURL", "XDG_STATE_HOME", "KIGIT_LOOKUP_PACE_MS", "KIGIT_KEYRING", "KIGIT_LCSC"}) kigit::platform::set_env(v, "");
}

TEST_CASE("kigit bom --set-key: keys go into the keyring (secret on stdin), and move there from the file") {
    TempDir tmp;
    fs::path ring = tmp / "ring", state = tmp / "state";
    fs::create_directories(ring);
    // A stand-in secret-tool: keeps each secret as a file named by its name
    // attribute, and notes its arguments.
    fs::path tool = tmp / "secret-tool";
    std::ofstream(tool) << "#!/bin/sh\n"
                           "D=\"" << ring.string() << "\"\n"
                           "echo \"$*\" >> \"$D/args.log\"\n"
                           "cmd=$1; shift; name=; prev=\n"
                           "for a in \"$@\"; do [ \"$prev\" = name ] && name=$a; prev=$a; done\n"
                           "case $cmd in\n"
                           "  store) cat > \"$D/s_$name\" ;;\n"
                           "  lookup) [ -f \"$D/s_$name\" ] && cat \"$D/s_$name\" || exit 1 ;;\n"
                           "  clear) rm -f \"$D/s_$name\" ;;\n"
                           "esac\n";
    fs::permissions(tool, fs::perms::owner_all);
    kigit::platform::set_env("KIGIT_SECRET_TOOL", tool.string());
    kigit::platform::set_env("XDG_STATE_HOME", state.string());
    kigit::platform::set_env("KIGIT_LOG_DIR", "");
    kigit::platform::set_env("KIGIT_MOUSER_API_KEY", "");
    kigit::platform::set_env("KIGIT_KEYRING", "");
    fs::path keys = state / "kigit/parts-keys.json";
    std::string bin = quote(KIGIT_BIN);

    // Saved: into the keyring, through stdin; the file has none of it.
    RunResult set = run("printf 'RING-KEY\\n' | " + bin + " bom --no-log --set-key mouser");
    REQUIRE(set.code == 0);
    CHECK(set.err.find("keyring") != std::string::npos);
    CHECK(read_text(ring / "s_mouser") == "RING-KEY");
    CHECK(read_text(ring / "args.log").find("RING-KEY") == std::string::npos); // never an argument
    CHECK((!fs::exists(keys) || read_text(keys).find("RING-KEY") == std::string::npos));
    json status = parse(run_kigit("bom --no-log --keys"));
    CHECK(status["mouser"]["set"] == true);
    CHECK(status["mouser"]["where"] == "keyring");
    CHECK(status["store"]["keyring"] == true);
    CHECK(status.dump().find("RING-KEY") == std::string::npos);

    // Digi-Key: the ID and secret in the keyring, the site and currency in the file.
    REQUIRE(run("printf 'DK-ID\\nDK-SECRET\\nUK GBP\\n' | " + bin + " bom --no-log --set-key digikey").code == 0);
    CHECK(read_text(ring / "s_digikey").find("DK-SECRET") != std::string::npos);
    json file = json::parse(read_text(keys));
    CHECK(file["digikey"]["currency"] == "GBP");
    CHECK(!file["digikey"].contains("client_secret"));
    status = parse(run_kigit("bom --no-log --keys"));
    CHECK(status["digikey"]["where"] == "keyring");
    CHECK(status["digikey"]["site"] == "UK");

    // Removed: from the keyring too.
    REQUIRE(run("printf '\\n' | " + bin + " bom --no-log --set-key mouser").code == 0);
    CHECK(!fs::exists(ring / "s_mouser"));

    // A key left in the file (from an older kigit) moves into the keyring when it's next read.
    file = json::parse(read_text(keys));
    file["mouser"] = "OLD-FILE-KEY";
    write_text(keys, file.dump());
    status = parse(run_kigit("bom --no-log --keys"));
    CHECK(status["mouser"]["where"] == "keyring");
    CHECK(read_text(ring / "s_mouser") == "OLD-FILE-KEY");
    CHECK(read_text(keys).find("OLD-FILE-KEY") == std::string::npos);

    // No keyring answering: the file, and said so.
    fs::path broken = tmp / "broken-tool";
    std::ofstream(broken) << "#!/bin/sh\necho 'Cannot autolaunch D-Bus without X11 $DISPLAY' >&2\nexit 1\n";
    fs::permissions(broken, fs::perms::owner_all);
    kigit::platform::set_env("KIGIT_SECRET_TOOL", broken.string());
    RunResult fallback = run("printf 'FILE-KEY\\n' | " + bin + " bom --no-log --set-key mouser");
    REQUIRE(fallback.code == 0);
    CHECK(fallback.err.find("not encrypted") != std::string::npos);
    CHECK(fallback.err.find("D-Bus") != std::string::npos);
    CHECK(json::parse(read_text(keys))["mouser"] == "FILE-KEY");
    status = parse(run_kigit("bom --no-log --keys"));
    CHECK(status["mouser"]["where"] == "file");
    CHECK(status["store"]["keyring"] == false);
    for (const char* v : {"KIGIT_SECRET_TOOL", "XDG_STATE_HOME"}) kigit::platform::set_env(v, "");
}
#endif

TEST_CASE("kigit bom --write: part information only, checked, with a backup to restore") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    fs::path sch = tmp / "board/demo.kicad_sch";
    const std::string before = read_text(sch);
    auto write = [&](const std::string& edits, const std::string& extra = "") {
        write_text(tmp / "edits.json", edits);
        return run_kigit("bom --no-log --write " + quote((tmp / "edits.json").string()) + " " + extra + " " +
                         quote(sch.string()));
    };

    // Refused, and nothing written: KiCad's own fields, unknown parts, a commit.
    RunResult r = write(R"([{"refs": ["R1"], "field": "Value", "value": "2k"}])");
    CHECK(r.code == 1);
    CHECK(r.err.find("KiCad's own fields") != std::string::npos);
    CHECK(write(R"([{"refs": ["R99"], "field": "MPN", "value": "x"}])").code == 1);
    CHECK(write(R"([{"refs": ["R1"], "field": "MPN", "value": "x"}])", "HEAD").code == 1);
    CHECK(read_text(sch) == before);

    // KiCad has it open: refused unless --force.
    write_text(tmp / "board/~demo.kicad_sch.lck", "");
    r = write(R"([{"refs": ["R1", "R3"], "field": "MPN", "value": "RC0603FR-071KL"}])");
    CHECK(r.code == 1);
    CHECK(r.err.find("KiCad has demo.kicad_sch open") != std::string::npos);
    CHECK(read_text(sch) == before);
    r = write(R"([{"refs": ["R1", "R3"], "field": "MPN", "value": "RC0603FR-071KL"}])", "--force");
    REQUIRE(r.code == 0);
    fs::remove(tmp / "board/~demo.kicad_sch.lck");
    json out = json::parse(r.out);
    CHECK(out["fields"] == 2);
    CHECK(out["written"] == json::array({"demo.kicad_sch"}));

    // The BOM sees it; the backup puts the file back as it was.
    json bom = parse(run_kigit("bom --no-log --json " + quote(sch.string())));
    bool found = false;
    for (const auto& l : bom["lines"])
        if (l["mpn"] == "RC0603FR-071KL") found = l["refs"] == json::array({"R1", "R3"});
    CHECK(found);
    CHECK(fs::exists(tmp / "board/.kigit/.gitignore"));
    RunResult back = run_kigit("bom --no-log --restore " + quote(out["backup"].get<std::string>()));
    CHECK(back.code == 0);
    CHECK(read_text(sch) == before);
    CHECK(run_kigit("bom --no-log --restore " + quote(tmp.path().string())).code == 1); // not a backup folder

    // Renaming a field (a column's title): the values move to the new name.
    REQUIRE(write(R"([{"refs": ["R1", "R3"], "field": "Voltage", "value": "50V"}])").code == 0);
    r = write(R"([{"refs": ["R1", "R2", "R3"], "field": "Voltage", "rename": "Voltage rating"}])");
    REQUIRE(r.code == 0);
    CHECK(json::parse(r.out)["fields"] == 2); // R2 has no Voltage field: left alone
    std::string after = read_text(sch);
    auto count = [&](const std::string& what) {
        int n = 0;
        for (size_t at = after.find(what); at != std::string::npos; at = after.find(what, at + 1)) ++n;
        return n;
    };
    CHECK(count("(property \"Voltage rating\" \"50V\"") == 2);
    CHECK(count("(property \"Voltage\"") == 0);
    CHECK(write(R"([{"refs": ["R1"], "field": "Voltage rating", "rename": "Footprint"}])").code == 1); // KiCad's own
}

TEST_CASE("--rewritten: where an amended commit went") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    std::string dir = quote(tmp.path().string());
    std::string before = run("git -C " + dir + " rev-parse HEAD").out.substr(0, 40);
    REQUIRE(run("git -C " + dir + " commit -q --amend -m reworded").code == 0);
    std::string after = run("git -C " + dir + " rev-parse HEAD").out.substr(0, 40);

    json r = parse(run_kigit("--rewritten " + before + " " + after + " -C " + dir));
    REQUIRE(r["commits"].size() == 2);
    CHECK(r["commits"][0]["live"] == false);
    REQUIRE(r["commits"][0]["matches"].size() == 1);
    CHECK(r["commits"][0]["matches"][0]["hash"] == after);
    CHECK(r["commits"][0]["matches"][0]["subject"] == "reworded");
    CHECK(r["commits"][1]["live"] == true);
    CHECK(run_kigit("--rewritten HEAD -C " + dir).code == 2); // hashes only
}

#ifndef _WIN32
// A stand-in kicad-cli: says `version` (or fails it, for "unknown"), turns
// down what KiCad 8 doesn't have (as KiCad does: "Unknown argument"), and
// writes a placeholder where a real one would write its output. Every call
// is logged, so the test can see what kigit asked for.
static fs::path fake_kicad_cli(const fs::path& dir, const std::string& version) {
    fs::path cli = dir / "kicad-cli";
    std::ofstream(cli) << "#!/bin/sh\n"
                          "echo \"$*\" >> \"" << (dir / "calls.log").string() << "\"\n"
                          "if [ \"$1\" = version ]; then " << (version.empty() ? "exit 1" : "echo " + version) << "; exit 0; fi\n"
                          "if [ \"$1 $2\" = \"pcb render\" ]; then echo 'Unknown argument: render' >&2; exit 1; fi\n"
                          "out=''; prev=''\n"
                          "for a in \"$@\"; do\n"
                          "  case \"$a\" in --include-pads|--include-silkscreen|--include-soldermask) "
                          "echo \"Unknown argument: $a\" >&2; exit 1;; esac\n"
                          "  [ \"$prev\" = --output ] && out=\"$a\"; prev=\"$a\"\n"
                          "done\n"
                          "echo placeholder > \"$out\"\n";
    fs::permissions(cli, fs::perms::owner_all);
    return cli;
}

TEST_CASE("--3d and --render with KiCad 8 (or an older kicad-cli)") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    std::string dir = quote((tmp / "board").string());
    // The fixture board is in KiCad 10's format, which KiCad 8 can't read: the
    // working tree's copy (what --3d and --render use by default) as KiCad 8's.
    fs::path pcb = tmp / "board" / "demo.kicad_pcb";
    std::string text = read_text(pcb);
    size_t at = text.find("(version ");
    REQUIRE(at != std::string::npos);
    text.replace(at, text.find(')', at) - at + 1, "(version 20240108)");
    std::ofstream(pcb, std::ios::binary) << text;
    for (const std::string version : {"8.0.5", ""}) {  // KiCad 8, and one whose version is unknown
        CAPTURE(version);
        fs::path bin = tmp / ("cli" + version);
        fs::create_directories(bin);
        kigit::platform::set_env("KIGIT_KICAD_CLI", fake_kicad_cli(bin, version).string());
        RunResult made = run_kigit("--3d -o " + quote((tmp / "b.glb").string()) + " -C " + dir);
        INFO("stderr: " << made.err);
        CHECK(made.code == 0);
        CHECK(made.err.find("without pads, silkscreen or solder mask") != std::string::npos);  // said
        std::string calls = read_text(bin / "calls.log");
        CHECK(calls.find("pcb export glb --include-tracks --include-zones --force --output") != std::string::npos);

        RunResult pic = run_kigit("--render -o " + quote((tmp / "pic.png").string()) + " -C " + dir);
        INFO("stderr: " << pic.err);
        CHECK(pic.code == 0);
        CHECK(pic.out.find("pic.svg") != std::string::npos);  // no 3D render: a 2D picture, as .svg
        CHECK(fs::exists(tmp / "pic.svg"));
        CHECK(read_text(bin / "calls.log").find("pcb export svg --layers") != std::string::npos);
        fs::remove(tmp / "pic.svg");
    }
    // A board saved by a newer KiCad than KiCad 8 can read: said in words.
    fs::path bin = tmp / "cli8.0.5";  // the KiCad 8 one from above
    kigit::platform::set_env("KIGIT_KICAD_CLI", (bin / "kicad-cli").string());
    fs::path newer = tmp / "newer" / "x.kicad_pcb";
    fs::create_directories(newer.parent_path());
    std::ofstream(newer) << "(kicad_pcb\n\t(version 20241229)\n\t(generator \"pcbnew\")\n)\n";
    RunResult old = run_kigit("--render -o " + quote((tmp / "n.png").string()) + " -C " + quote(newer.string()));
    CHECK(old.code == 1);
    CHECK(old.err.find("saved by a newer KiCad (file version 20241229)") != std::string::npos);
    kigit::platform::set_env("KIGIT_KICAD_CLI", "");
}

TEST_CASE("--3d selects the exact board with REV:PATH") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    write_text(tmp / "study/local board.kicad_pcb", read_text(fixture("v2/demo.kicad_pcb")));
    fs::path bin = tmp / "cli";
    fs::create_directories(bin);
    kigit::platform::set_env("KIGIT_KICAD_CLI", fake_kicad_cli(bin, "10.0.0").string());
    std::string cmd = "--3d --no-log -C " + quote((tmp / "board").string()) + " -o " + quote((tmp / "b.glb").string());
    auto historical = run_kigit(cmd + " HEAD~1:hw/demo.kicad_pcb");
    auto local = run_kigit(cmd + " " + quote("LOCAL:study/local board.kicad_pcb"));
    auto missing = run_kigit(cmd + " HEAD:hw/demo.kicad_pcb");
    kigit::platform::set_env("KIGIT_KICAD_CLI", "");
    CHECK_MESSAGE(historical.code == 0, historical.err);
    CHECK_MESSAGE(local.code == 0, local.err);
    CHECK(missing.code == 1);
    CHECK(missing.err.find("does not exist or cannot be read at HEAD:hw/demo.kicad_pcb") != std::string::npos);
    auto calls = read_text(bin / "calls.log");
    CHECK(calls.find("/hw/demo.kicad_pcb") != std::string::npos);
    CHECK(calls.find("/study/local board.kicad_pcb") != std::string::npos);
}
#endif

#ifndef _WIN32
TEST_CASE("--3d --disk: a board file on disk, no git") {
    TempDir tmp;
    fs::path folder = tmp / "copy";  // not a git repository
    fs::create_directories(folder / "3d");
    fs::copy_file(fixture("v2/demo.kicad_pcb"), folder / "demo.kicad_pcb");
    fs::copy_file(fixture("demo.kicad_pro"), folder / "demo.kicad_pro");
    std::ofstream(folder / "3d" / "part.step") << "ISO-10303-21;";
    fs::path bin = tmp / "cli";
    fs::create_directories(bin);
    // A stand-in kicad-cli that also notes which files it was given next to the board.
    fs::path cli = bin / "kicad-cli";
    std::ofstream(cli) << "#!/bin/sh\n"
                          "if [ \"$1\" = version ]; then echo 10.0.0; exit 0; fi\n"
                          "out=''; prev=''; last=''\n"
                          "for a in \"$@\"; do [ \"$prev\" = --output ] && out=\"$a\"; prev=\"$a\"; last=\"$a\"; done\n"
                          "ls -R \"$(dirname \"$last\")\" > \"" << (bin / "seen.txt").string() << "\"\n"
                          "echo placeholder > \"$out\"\n";
    fs::permissions(cli, fs::perms::owner_all);
    kigit::platform::set_env("KIGIT_KICAD_CLI", cli.string());
    std::string glb = (tmp / "b.glb").string();
    RunResult made = run_kigit("--3d --disk " + quote((folder / "demo.kicad_pcb").string()) + " -o " + quote(glb));
    INFO("stderr: " << made.err);
    CHECK(made.code == 0);
    CHECK(fs::exists(glb));
    std::string seen = read_text(bin / "seen.txt");
    CHECK(seen.find("demo.kicad_pro") != std::string::npos);  // its project file came along
    CHECK(seen.find("part.step") != std::string::npos);       // and its folder's 3D models
    CHECK(run_kigit("--3d --disk " + quote((tmp / "nope.kicad_pcb").string())).code == 1);
    kigit::platform::set_env("KIGIT_KICAD_CLI", "");
    CHECK(run_kigit("--disk " + quote((folder / "demo.kicad_pcb").string())).code == 2);  // only with --3d
    CHECK(run_kigit("--3d --disk HEAD " + quote((folder / "demo.kicad_pcb").string())).code == 2);  // no revisions
}
#endif

TEST_CASE("--3d: one revision, made by kicad-cli") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    std::string dir = quote((tmp / "board").string());
    CHECK(run_kigit("--3d HEAD~1 HEAD -C " + dir).code == 2); // one revision only

    // Without kicad-cli: a clear message.
    kigit::platform::set_env("KIGIT_KICAD_CLI", (tmp / "no-kicad-cli").string());
    RunResult missing = run_kigit("--3d -C " + dir);
    CHECK(missing.code == 1);
    CHECK(missing.err.find("kicad-cli") != std::string::npos);
    kigit::platform::set_env("KIGIT_KICAD_CLI", "");

    // With KiCad installed: a real .glb (binary glTF) of an older commit,
    // whose board was in another folder then.
    if (!kigit::platform::find_kicad_cli()) return;
    std::string glb = (tmp / "out.glb").string();
    RunResult made = run_kigit("--3d HEAD~1 -o " + quote(glb) + " -C " + dir);
    INFO("stderr: " << made.err);
    REQUIRE(made.code == 0);
    CHECK(made.out.find("out.glb") != std::string::npos);
    CHECK(read_text(glb).substr(0, 4) == "glTF");

    // A part whose model file doesn't exist: listed on stderr for the GUI.
    std::string pcb = read_text(tmp / "board/demo.kicad_pcb");
    size_t fp = pcb.find("(footprint \"Demo:R\"");
    REQUIRE(fp != std::string::npos);
    pcb.insert(pcb.find('\n', fp) + 1, "\t\t(model \"${KIPRJMOD}/no-such-model.step\")\n");
    write_text(tmp / "board/demo.kicad_pcb", pcb);
    RunResult lacking = run_kigit("--3d -o " + quote((tmp / "local.glb").string()) + " -C " + dir);
    INFO("stderr: " << lacking.err);
    CHECK(lacking.code == 0);
    CHECK(lacking.err.find("1 part has no 3D model") != std::string::npos);
    CHECK(lacking.err.find("missing 3D model: R1\t") != std::string::npos);
    CHECK(lacking.err.find("no-such-model.step") != std::string::npos);

#ifndef _WIN32
    // Two at once into one folder (the GUI's side-by-side view): kicad-cli's
    // scratch file next to its output mustn't be shared.
    std::string a = (tmp / "a.glb").string(), b = (tmp / "b.glb").string();
    run(quote(KIGIT_BIN) + " --no-log -q --3d HEAD -o " + quote(a) + " -C " + dir + " & " +
                         quote(KIGIT_BIN) + " --no-log -q --3d HEAD~1 -o " + quote(b) + " -C " + dir +
                         " & wait");
    CHECK(read_text(a).substr(0, 4) == "glTF");
    CHECK(read_text(b).substr(0, 4) == "glTF");
    for (const auto& e : fs::directory_iterator(tmp.path()))
        CHECK(e.path().filename().string().find("tempfile") == std::string::npos);
#endif
}

TEST_CASE("--render: a picture of the board on disk, by kicad-cli") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    std::string dir = quote((tmp / "board").string());
    if (!kigit::platform::find_kicad_cli()) {
        CHECK(run_kigit("--render -o x.png -C " + dir).code == 1); // says why
        return;
    }
    CHECK(run_kigit("--render -C " + dir).code == 1); // needs -o
    std::string png = (tmp / "pics/board.png").string();
    RunResult r = run_kigit("--render -o " + quote(png) + " -C " + dir);
    INFO("stderr: " << r.err);
    REQUIRE(r.code == 0);
    CHECK(r.out.find("board.png") != std::string::npos);
    CHECK(read_text(png).substr(1, 3) == "PNG");
}

TEST_CASE("kigit example: the example project's history, the same everywhere") {
    TempDir tmp;
    std::string dir = (tmp / "ex").string();
    const fs::path examples = fs::path(KIGIT_FIXTURES) / ".." / ".." / "examples";
    kigit::platform::set_env("KIGIT_EXAMPLES_DIR", examples.string());
    RunResult made = run_kigit("example " + quote(dir));
    RunResult repeated = run_kigit("example " + quote(dir));
    kigit::platform::set_env("KIGIT_EXAMPLES_DIR", "");
    INFO("stderr: " << made.err);
    REQUIRE(made.code == 0);
    CHECK(made.out.find("hardware") != std::string::npos); // the project folder
    RunResult log = run("git -C " + quote(dir) + " log --format=%H%x20%s");
    CHECK(std::count(log.out.begin(), log.out.end(), '\n') == 6);
    // Fixed authors, UTC dates and no line-ending conversion: the same commits
    // for everyone, on every OS (the reviews name them). Pinned on purpose:
    // after changing the example (tools/make_example.py), update these.
    CHECK(log.out.find("First board") != std::string::npos);
    CHECK(run("git -C " + quote(dir) + " rev-list --max-parents=0 HEAD").out.substr(0, 40) == "791d17b7cb4fd78a351a15d45783b3ad195d3e11");
    CHECK(run("git -C " + quote(dir) + " rev-parse HEAD").out.substr(0, 40) == "b35493eae535b732fff2a2d632f584bf62b7b0d7");
    CHECK(!run("git -C " + quote(dir) + " status --porcelain").out.empty()); // an uncommitted change too
    // Commits named in the reviews are filled in.
    std::string review = read_text(tmp / "ex/hardware/reviews/3b6d1f22.md");
    CHECK(review.find("{{") == std::string::npos);
    CHECK(review.find(run("git -C " + quote(dir) + " rev-parse HEAD~3").out.substr(0, 40)) != std::string::npos);
    // Not over an existing project.
    CHECK(repeated.code == 1);
    CHECK(repeated.err.find("already exists") != std::string::npos);
}

TEST_CASE("kigit example: a CRLF checkout (git on Windows) gives the same commits") {
    TempDir tmp;
    const fs::path src = fs::path(KIGIT_FIXTURES) / ".." / ".." / "examples";
    for (const auto& e : fs::recursive_directory_iterator(src)) {
        fs::path to = tmp / "crlf" / fs::relative(e.path(), src);
        if (e.is_directory()) { fs::create_directories(to); continue; }
        std::string text = read_text(e.path()), crlf;
        for (char c : text) crlf += c == '\n' ? std::string("\r\n") : std::string(1, c);
        std::ofstream(to, std::ios::binary) << crlf;
    }
    kigit::platform::set_env("KIGIT_EXAMPLES_DIR", (tmp / "crlf").string());
    RunResult made = run_kigit("example " + quote((tmp / "ex").string()));
    kigit::platform::set_env("KIGIT_EXAMPLES_DIR", "");
    INFO("stderr: " << made.err);
    REQUIRE(made.code == 0);
    CHECK(run("git -C " + quote((tmp / "ex").string()) + " rev-parse HEAD").out.substr(0, 40) ==
          "b35493eae535b732fff2a2d632f584bf62b7b0d7");
}

TEST_CASE("kigit uninstall: only an installed kigit, only its own files") {
    // A build folder isn't an install: nothing to do.
    RunResult build = run_kigit("uninstall --yes");
    CHECK(build.code == 1);
    CHECK(build.err.find("isn't an installed kigit") != std::string::npos);
    CHECK(fs::exists(KIGIT_BIN));
#ifndef _WIN32
    // An installed layout: <prefix>/bin/kigit, share/kigit, libexec/kigit,
    // in a folder (bin) that other programs share.
    TempDir tmp;
    const fs::path prefix = tmp / "prefix";
    fs::create_directories(prefix / "bin");
    fs::create_directories(prefix / "share" / "kigit" / "gui");
    fs::create_directories(prefix / "libexec" / "kigit");
    std::ofstream(prefix / "bin" / "other-tool") << "x";
    fs::copy_file(KIGIT_BIN, prefix / "bin" / "kigit");
    fs::permissions(prefix / "bin" / "kigit", fs::perms::owner_all);
    fs::create_directories(tmp / "state" / "kigit" / "log");  // the app folder, here
    kigit::platform::set_env("XDG_STATE_HOME", (tmp / "state").string());
    const std::string installed = quote((prefix / "bin" / "kigit").string());

    RunResult no = run("echo n | " + installed + " uninstall");
    CHECK(no.code == 1);
    CHECK(fs::exists(prefix / "bin" / "kigit"));  // asked, said no
    CHECK(no.err.find("the kigit program") != std::string::npos);  // says what each thing is
    CHECK(no.err.find("Your projects are not touched") != std::string::npos);
    CHECK(no.err.find("--purge deletes that too") != std::string::npos);
    fs::create_directories(tmp / "state" / "kigit" / "example");
    RunResult warned = run("echo n | " + installed + " uninstall --purge");
    CHECK(warned.err.find("WARNING: the example project") != std::string::npos);  // what --purge also takes
    CHECK(warned.err.find("session logs") != std::string::npos);
    CHECK(fs::exists(tmp / "state" / "kigit" / "example"));

    RunResult yes = run(installed + " uninstall --yes");
    INFO("stderr: " << yes.err);
    CHECK(yes.code == 0);
    CHECK(!fs::exists(prefix / "bin" / "kigit"));
    CHECK(!fs::exists(prefix / "share" / "kigit"));
    CHECK(!fs::exists(prefix / "libexec" / "kigit"));
    CHECK(fs::exists(prefix / "bin" / "other-tool"));  // the shared folders and what else is in them stay
    CHECK(fs::exists(prefix / "share"));
    CHECK(fs::exists(tmp / "state" / "kigit"));  // the app folder only with --purge

    fs::copy_file(KIGIT_BIN, prefix / "bin" / "kigit");
    fs::permissions(prefix / "bin" / "kigit", fs::perms::owner_all);
    fs::create_directories(prefix / "share" / "kigit");
    CHECK(run(installed + " uninstall --yes --purge").code == 0);
    CHECK(!fs::exists(tmp / "state" / "kigit"));
    CHECK(fs::exists(tmp / "state"));
    kigit::platform::set_env("XDG_STATE_HOME", "");
#endif
}

TEST_CASE("diff across the folder rename, as JSON on stdout") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    std::string board = quote((tmp / "board/demo.kicad_pcb").string());

    RunResult r = run_kigit("-n --json -o - -C " + board + " HEAD~3..HEAD");
    json d = parse(r);
    CHECK(r.err.find("moved or renamed") != std::string::npos); // hw/ -> board/
    CHECK(d["meta"]["old"]["subject"] == "v1: first board");
    CHECK(d["meta"]["old"]["hash"].get<std::string>().size() == 40); // full hash, for review anchors

    // PCB: R2 and a track moved; schematic: C1 added, R2's value changed.
    int moved = 0;
    for (const auto& n : d["nets"]) moved += n["moved"].get<int>();
    CHECK(moved == 3);
    bool c1_added = false, r2_value = false;
    for (const auto& s : d["schematic_diff"]["symbols"]) {
        if (s["ref_after"] == "C1" && s["status"] == "added") c1_added = true;
        if (s["ref_after"] == "R2")
            for (const auto& f : s["fields"]) r2_value |= f["field"] == "Value" && f["after"] == "4k7";
    }
    CHECK(c1_added);
    CHECK(r2_value);

    // Footprints and pours: R1's pads changed within the footprint; the GND
    // pour was only refilled, the VCC pour's outline was edited.
    bool r1_pads = false;
    for (const auto& f : d["footprints"]) r1_pads |= f["ref"] == "R1" && f["pads"] == true;
    CHECK(r1_pads);
    std::set<std::string> zone_kinds;
    for (const auto& z : d["zone_changes"]) zone_kinds.insert(z["net"].get<std::string>() + ":" + z["kind"].get<std::string>());
    CHECK(zone_kinds == std::set<std::string>{"GND:refilled", "VCC:outline"});
}

TEST_CASE("--silkscreen is opt-in") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    std::string board = quote((tmp / "board/demo.kicad_pcb").string());
    CHECK(parse(run_kigit("-n --json -o - -C " + board + " HEAD~3..HEAD"))["silk"].is_null());
    json with = parse(run_kigit("-n --json -o - --silkscreen -C " + board + " HEAD~3..HEAD"));
    REQUIRE(with["silk"].is_array());
    CHECK(with["silk"].size() > 0);
}

TEST_CASE("revisions given newest-first are swapped") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    std::string board = quote((tmp / "board/demo.kicad_pcb").string());
    json d = parse(run_kigit("-n --json -o - -C " + board + " HEAD..HEAD~3"));
    CHECK(d["meta"]["old"]["subject"] == "v1: first board");
    CHECK(d["meta"]["new"]["subject"] == "move project folder");
}

TEST_CASE("REV:PATH chooses each board and schematic, and follows the revision order") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    write_text(tmp / "board/trial.kicad_pcb", read_text(fixture("v1/demo.kicad_pcb")));
    write_text(tmp / "board/trial.kicad_sch", read_text(fixture("v1/demo.kicad_sch")));
    fixture_git(tmp, {"add", "board"});
    fixture_git(tmp, {"commit", "-qm", "trial board"});
    std::string cmd = "-n --no-log --json -C " + quote((tmp / "board").string());
    auto same = parse(run_kigit(cmd + " -o - --source --silkscreen HEAD:board/trial.kicad_pcb HEAD:board/demo.kicad_pcb"));
    CHECK(same["meta"]["old"]["path"] == "board/trial.kicad_pcb");
    CHECK(same["meta"]["new"]["path"] == "board/demo.kicad_pcb");
    CHECK(same["meta"]["old"]["hash"] == same["meta"]["new"]["hash"]);
    CHECK(same["schematic"]["old"].is_object());
    CHECK(same["schematic"]["new"].is_object());
    CHECK(std::any_of(same["schematic_diff"]["symbols"].begin(), same["schematic_diff"]["symbols"].end(),
                      [](const json& s) { return s["ref_after"] == "C1" && s["status"] == "added"; }));
    CHECK(same["src"].size() > 0);
    CHECK(same["silk"].size() > 0);
    CHECK(same["meta"]["warnings"].empty());

    std::string newest_first = " HEAD:board/trial.kicad_pcb HEAD~2:hw/demo.kicad_pcb";
    auto swapped = parse(run_kigit(cmd + " -o -" + newest_first));
    CHECK(swapped["meta"]["old"]["path"] == "hw/demo.kicad_pcb");
    CHECK(swapped["meta"]["new"]["path"] == "board/trial.kicad_pcb");
    auto ordered = parse(run_kigit("--no-log --json --no-swap -o -" + newest_first + " " +
                                  quote((tmp / "board/demo.kicad_pcb").string())));
    CHECK(ordered["meta"]["old"]["path"] == "board/trial.kicad_pcb");
    CHECK(ordered["meta"]["new"]["path"] == "hw/demo.kicad_pcb");

    write_text(tmp / "board/disk only/a.kicad_pcb", read_text(fixture("v2/demo.kicad_pcb")));
    write_text(tmp / "board/disk only/a.kicad_sch", read_text(fixture("v2/demo.kicad_sch")));
    auto out = tmp / "diff.json";
    auto local = run_kigit(cmd + " -q -o " + quote(out.string()) + " " + quote("LOCAL:board/disk only/a.kicad_pcb") +
                           " HEAD demo.kicad_pcb");
    REQUIRE_MESSAGE(local.code == 0, local.err);
    CHECK(local.out.find("diff.json") != std::string::npos);
    auto disk = json::parse(read_text(out));
    CHECK(disk["meta"]["old"]["path"] == "board/demo.kicad_pcb");
    CHECK(disk["meta"]["new"]["local"] == true);
    CHECK(disk["meta"]["new"]["path"] == "board/disk only/a.kicad_pcb");
    CHECK(disk["schematic"]["new"].is_object());
    auto mixed = parse(run_kigit(cmd + " -o - HEAD:board/trial.kicad_pcb LOCAL demo.kicad_pcb"));
    CHECK(mixed["meta"]["new"]["path"] == "board/demo.kicad_pcb");
}

TEST_CASE("REV:PATH rejects missing boards, absolute paths, traversal and ranges") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    std::string cmd = "--no-log --json -o - -C " + quote(tmp.path().string()) + " ";
    for (const std::string spec : {"HEAD:hw/demo.kicad_pcb", "LOCAL:hw/demo.kicad_pcb"}) {
        CAPTURE(spec);
        auto missing = run_kigit(cmd + spec + " HEAD:board/demo.kicad_pcb");
        CHECK(missing.code == 1);
        CHECK(missing.out.empty());
        CHECK(missing.err.find("does not exist or cannot be read at " + spec) != std::string::npos);
    }
    for (const std::string spec : {"HEAD:/board/demo.kicad_pcb", "LOCAL:board/../board/demo.kicad_pcb",
                                   "HEAD:C:/board/demo.kicad_pcb", "HEAD:board\\demo.kicad_pcb"}) {
        CAPTURE(spec);
        auto bad = run_kigit(cmd + quote(spec) + " HEAD:board/demo.kicad_pcb");
        CHECK(bad.code == 1);
        CHECK(bad.err.find("invalid board path") != std::string::npos);
    }
    for (const std::string spec : {"HEAD..HEAD:board/demo.kicad_pcb", "HEAD:board/demo.kicad_pcb..HEAD",
                                   "HEAD:board/demo.kicad_pcb"}) {
        CAPTURE(spec);
        auto bad = run_kigit(cmd + spec);
        CHECK(bad.code == 2);
        CHECK(bad.err.find("two separate revision arguments") != std::string::npos);
    }
}

TEST_CASE("drive-letter and existing colon paths are board file arguments") {
    TempDir tmp;
    write_text(tmp / "plain.kicad_pcb", read_text(fixture("v2/demo.kicad_pcb")));
    std::string args = " --no-log --json -o - plain.kicad_pcb -C " + quote(tmp.path().string());
    for (const std::string path : {"C:\\no-such-dir\\old.kicad_pcb", "C:/no-such-dir/old.kicad_pcb"}) {
        CAPTURE(path);
        auto bad = run_kigit(quote(path) + args);
        CHECK(bad.code == 1);
        CHECK(bad.err.find("no such board file") != std::string::npos);
    }
#ifndef _WIN32
    write_text(tmp / "HEAD:existing.kicad_pcb", read_text(fixture("v1/demo.kicad_pcb")));
    auto existing = parse(run_kigit("HEAD:existing.kicad_pcb" + args));
    CHECK(existing["meta"]["old"]["local"] == true);
    CHECK(existing["meta"]["old"]["short"] == "HEAD:existing");
#endif
}

TEST_CASE("--boards compares content at two revisions, including the working tree") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    write_text(tmp / ".gitignore", "ignored/\n");
    write_text(tmp / "board/same.kicad_pcb", "same\n");
    write_text(tmp / "board/remove.kicad_pcb", "removed\n");
    write_text(tmp / "board/.history/backup.kicad_pcb", "skipped\n");
    fixture_git(tmp, {"add", "-A"});
    fixture_git(tmp, {"commit", "-qm", "older boards"});
    write_text(tmp / "board/demo.kicad_pcb", "changed\n");
    write_text(tmp / "board/add board.kicad_pcb", "added\n");
    fs::remove(tmp / "board/remove.kicad_pcb");
    fixture_git(tmp, {"add", "-A"});
    fixture_git(tmp, {"commit", "-qm", "newer boards"});
    std::string cmd = "--no-log -C " + quote((tmp / "board").string()) + " --boards ";
    auto expected = json::array({
        {{"path", "board/add board.kicad_pcb"}, {"old", false}, {"new", true}, {"status", "added"}},
        {{"path", "board/demo.kicad_pcb"}, {"old", true}, {"new", true}, {"status", "changed"}},
        {{"path", "board/remove.kicad_pcb"}, {"old", true}, {"new", false}, {"status", "removed"}},
        {{"path", "board/same.kicad_pcb"}, {"old", true}, {"new", true}, {"status", "same"}},
    });
    CHECK(parse(run_kigit(cmd + "HEAD~1 HEAD"))["boards"] == expected);

    fs::rename(tmp / "board/add board.kicad_pcb", tmp / "board/untracked.kicad_pcb");
    write_text(tmp / "board/demo.kicad_pcb", "unstaged change\n");
    write_text(tmp / "board/build/backup.kicad_pcb", "skipped\n");
    write_text(tmp / "ignored/ignored.kicad_pcb", "ignored\n");
    expected[0]["old"] = true;
    expected[0]["new"] = false;
    expected[0]["status"] = "removed";
    expected.erase(2);
    expected.push_back({{"path", "board/untracked.kicad_pcb"}, {"old", false}, {"new", true}, {"status", "added"}});
    CHECK(parse(run_kigit(cmd + "HEAD LOCAL"))["boards"] == expected);
    std::swap(expected[0]["old"], expected[0]["new"]);
    std::swap(expected[3]["old"], expected[3]["new"]);
    expected[0]["status"] = "added";
    expected[3]["status"] = "removed";
    CHECK(parse(run_kigit(cmd + "LOCAL HEAD"))["boards"] == expected);
    CHECK(run_kigit(cmd + "HEAD").code == 2);

    for (int i = 0; i < 12; ++i)
        write_text(tmp / ("more/" + std::to_string(i) + ".kicad_pcb"), "untracked\n");
    auto log = tmp / "calls.log";
    auto many = parse(run_kigit("--log-level debug --log-file " + quote(log.string()) +
                              " -C " + quote(tmp.path().string()) + " --boards HEAD LOCAL"));
    CHECK(many["boards"].size() == 16);
    auto session = read_text(log);
    int git_calls = 0;
    for (size_t i = 0; (i = session.find("[debug] $ git -C ", i)) != std::string::npos; ++i) ++git_calls;
    CHECK(git_calls > 0);
    CHECK(git_calls <= 6);
}

TEST_CASE("the HTML page goes to stdout with -o -") {
    TempDir tmp;
    make_fixture_repo(tmp.path());
    RunResult r = run_kigit("-n -o - -C " + quote((tmp / "board/demo.kicad_pcb").string()) + " HEAD~1..HEAD");
    REQUIRE(r.code == 0);
    CHECK(r.out.rfind("<!doctype html>", 0) == 0);
    CHECK(r.out.find("/*KIGIT_DATA*/") == std::string::npos); // data was filled in
}

TEST_CASE("--files compares two board files without git") {
    RunResult r = run_kigit("-n --json -o - --files " + quote(fixture("v1/demo.kicad_pcb").string()) + " " +
                        quote(fixture("v2/demo.kicad_pcb").string()));
    json d = parse(r);
    CHECK(d["meta"]["old"]["short"] == "v1");
    CHECK(d["meta"]["new"]["short"] == "v2");
}

TEST_CASE("errors: clear message, non-zero exit") {
    TempDir tmp;
    make_fixture_repo(tmp / "repo");
    std::string board = quote((tmp / "repo/board/demo.kicad_pcb").string());

    std::string out = quote((tmp / "out.html").string());
    RunResult bad_rev = run_kigit("-n -o " + out + " -C " + board + " nope..HEAD");
    CHECK(bad_rev.code == 1);
    CHECK(bad_rev.err.find("unknown revision 'nope'") != std::string::npos);

    // (A copy outside any git repo; tests/fixtures itself is inside kigit's repo.)
    write_text(tmp / "loose/demo.kicad_pcb", read_text(fixture("v1/demo.kicad_pcb")));
    RunResult no_repo = run_kigit("-n -o " + out + " -C " + quote((tmp / "loose").string()));
    CHECK(no_repo.code == 1);
    CHECK(no_repo.err.find("not in a git repository") != std::string::npos);

    RunResult bad_opt = run_kigit("--frobnicate");
    CHECK(bad_opt.code == 2);
}

TEST_CASE("log levels: the file and the console each have their own") {
    TempDir tmp;
    make_fixture_repo(tmp / "repo");
    std::string board = quote((tmp / "repo/board/demo.kicad_pcb").string());
    auto log_text = [&](const std::string& dir) {
        std::string all;
        for (const auto& e : fs::directory_iterator(tmp / dir)) all += read_text(e.path());
        return all;
    };

    // Defaults: everything in the file (git commands at debug), nothing on stderr.
    RunResult quiet = run_kigit("--log -C " + board + " --log-dir " + quote((tmp / "a").string()));
    CHECK(parse(quiet)["commits"].size() == 4); // stdout is only the data
    CHECK(quiet.err.find("[info]") == std::string::npos);
    std::string a = log_text("a");
    CHECK(a.find("[debug] $ git -C") != std::string::npos);
    CHECK(a.find("  [exit 0, ") != std::string::npos); // then how it went
    CHECK(a.find("[info] session start: kigit ") != std::string::npos);
    CHECK(a.find("| $ kigit --log -C ") != std::string::npos);
    CHECK(a.find("[info] history of") != std::string::npos);

    // The console at debug, the file at warning (nothing to warn about here).
    RunResult loud = run_kigit("--log -C " + board + " --log-dir " + quote((tmp / "b").string()) +
                               " --console-level debug --log-level warning");
    parse(loud);
    CHECK(loud.err.find("[debug] $ git") != std::string::npos);
    CHECK(log_text("b").empty());

    // From the environment; a flag wins over it.
    kigit::platform::set_env("KIGIT_CONSOLE_LEVEL", "info");
    RunResult env = run_kigit("--log -C " + board + " --no-log");
    RunResult flag = run_kigit("--log -C " + board + " --no-log --console-level warning");
    kigit::platform::set_env("KIGIT_CONSOLE_LEVEL", "");
    CHECK(env.err.find("[info] history of") != std::string::npos);
    CHECK(env.err.find("[debug]") == std::string::npos);
    CHECK(flag.err.find("[info]") == std::string::npos);

    RunResult bad = run_kigit("--log -C " + board + " --no-log --log-level loud");
    CHECK(bad.code == 2);
    CHECK(bad.err.find("unknown log level 'loud'") != std::string::npos);
    CHECK(run_kigit("bom --no-log --console-level warning " + board).code == 0); // kigit bom takes them too
}

// The KiCad files of one of the real OwlKit copies in
// tests/test_examples/non_git_files, copied outside any git repo.
static fs::path owl_copy(const TempDir& tmp, const std::string& name) {
    fs::path from = fixture("../test_examples/non_git_files/" + name), to = tmp / name;
    fs::create_directories(to);
    for (const auto& e : fs::directory_iterator(from))
        if (e.is_regular_file() && e.path().extension().string().rfind(".kicad_", 0) == 0)
            fs::copy_file(e.path(), to / e.path().filename());
    return to;
}

TEST_CASE("no git: two real copies of a board are compared, and the newer one's BOM read from disk") {
    TempDir tmp;
    fs::path old_dir = owl_copy(tmp, "OwlKit-38fc8742"), new_dir = owl_copy(tmp, "OwlKit-805531ee");
    std::string old_pcb = quote((old_dir / "owl_v1.kicad_pcb").string());
    std::string new_pcb = quote((new_dir / "owl_v1.kicad_pcb").string());

    // Found as a project, not in git.
    json found = parse(run_kigit("-C " + quote(new_dir.string()) + " --projects"));
    REQUIRE(found["projects"].size() == 1);
    CHECK(found["projects"][0]["git"] == false);
    CHECK(found["projects"][0]["pcb"] == true);

    json d = parse(run_kigit("-n -q --json -o - --files " + old_pcb + " " + new_pcb));
    std::set<std::string> added, removed;
    for (const auto& f : d["footprints"]) {
        if (f["st"] == 1) added.insert(f["ref"].get<std::string>());
        if (f["st"] == 2) removed.insert(f["ref"].get<std::string>());
    }
    CHECK(added == std::set<std::string>{"C20", "C21", "D5", "R19", "R20", "SW2", "SW3"});
    CHECK(removed == std::set<std::string>{"SW1"});
    CHECK(d["nets"].size() == 79);
    CHECK(!d["schematic_diff"]["nets"].empty()); // the schematics (several sheets) are compared too

    // The BOM of the newer copy, read from disk (no git).
    json bom = parse(run_kigit("bom --json " + new_pcb));
    CHECK(bom["summary"]["parts"] == 69);
    CHECK(bom["summary"]["lines"] == 37);
    bool c20 = false;
    for (const auto& l : bom["lines"])
        for (const auto& r : l["refs"]) c20 = c20 || r == "C20";
    CHECK(c20); // a part only the newer copy has
}

}
