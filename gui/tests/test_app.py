"""Drives the GUI with NiceGUI's simulated user (no browser needed).

By default the tests use the demo project (fixture_repo.py, built in a
temporary folder) and kigit from ../build, so just:
    uv run pytest
Or point them at your own project and binary:
    KIGIT_BIN=../build/kigit KIGIT_PROJECT=~/my/board uv run pytest
KIGIT_PROJECT is the project folder itself (the tests also open its parent
folder to check the 2-level search).
"""

import asyncio
import json
import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest
from nicegui import ui
from nicegui.events import TableSelectionEventArguments
from nicegui.testing import User

from kigit_gui import app

from fixture_repo import make_fixture_repo

REPO_ROOT = Path(__file__).resolve().parents[2]


def _default_bin() -> str:
    for name in ("kigit", "kigit.exe", "Release/kigit.exe", "Debug/kigit.exe"):
        built = REPO_ROOT / "build" / name
        if built.exists():
            return str(built)
    return ""


def _fixture_project() -> str:
    """Builds the demo repo once per test run and returns its project folder."""
    tmp = Path(tempfile.mkdtemp(prefix="kigit-gui-test-"))
    atexit.register(shutil.rmtree, tmp, True)
    return str(make_fixture_repo(tmp / "repo"))


os.environ.setdefault("KIGIT_BIN", _default_bin())
PROJECT = os.environ.get("KIGIT_PROJECT") or _fixture_project()

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("KIGIT_BIN") or not PROJECT,
        reason="build kigit first (../build/kigit) or set KIGIT_BIN and KIGIT_PROJECT",
    ),
    pytest.mark.module_under_test(app),  # re-registers the page for each test
]


async def open_at(user: User, monkeypatch, folder: str) -> None:
    """Starts the GUI in `folder`, like `kigit gui FOLDER`."""
    monkeypatch.setenv("KIGIT_PROJECT", folder)
    await user.open("/")


def commit_table(user: User):
    return user.find(ui.table).elements.pop()


async def select(user: User, rows: list[dict]) -> None:
    """Selects table rows and notifies the app, as a click in the browser would.
    (The simulated user can't send selection data, so the table's selection
    handlers are called directly.)"""
    table = commit_table(user)
    with user.client:
        table.selected = rows
        args = TableSelectionEventArguments(sender=table, client=user.client, selection=rows)
        for handler in table._selection_handlers:  # noqa: SLF001
            handler(args)


async def test_lists_commits_with_working_tree_on_top(user: User, monkeypatch) -> None:
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    assert rows[0]["hash"] == "LOCAL" and rows[0]["subject"].startswith("HEAD")
    assert len(rows) > 2
    assert all(r["tip"] for r in rows)  # hover text with the full message


@pytest.fixture
def branched(tmp_path: Path, monkeypatch) -> Path:
    """A newer, unmerged tip off main's parent. HEAD stays on main."""
    from kigit_gui import sessions

    monkeypatch.setattr(sessions, "path", lambda: tmp_path / "sessions.json")
    project = make_fixture_repo(tmp_path / "repo")
    monkeypatch.setenv("GIT_AUTHOR_DATE", "2025-04-15T12:00:00")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2025-04-15T12:00:00")
    side = git(project, "commit-tree", "main^{tree}", "-p", "main^", "-m", "Side work")
    git(project, "branch", "side", side)
    git(project, "update-ref", "refs/remotes/origin/main", "main")
    git(project, "tag", "v1", "main")
    return project


async def test_all_branches_graph_and_compare(user: User, monkeypatch, branched: Path) -> None:
    from kigit_gui import kigit, sessions

    main = git(branched, "rev-parse", "main")
    side = git(branched, "rev-parse", "side")
    assert await kigit.merge_base(str(branched), main, side) == git(branched, "rev-parse", "main^")
    h = await kigit.history(str(branched))
    assert h.default_branch == "refs/remotes/origin/main" and side not in {c.hash for c in h.commits}
    for tag in ("v2", "v3", "v4"):
        git(branched, "tag", tag)
    await open_at(user, monkeypatch, str(branched))
    await user.should_see("5 commits on all branches", retries=50)
    rows = commit_table(user).rows
    local, other, head, base = rows[:4]
    assert [r["hash"] for r in rows[:3]] == ["LOCAL", side, main]
    assert [r["graph"]["lane"] for r in rows[:4]] == [0, 1, 0, 0]
    assert [r["hash"] for r in rows if r["head"]] == [main]
    assert f"HEAD is {head['short']}: move project folder" in local["tip"]
    assert local["graph"]["color"] == app.WORK_COLOR
    assert head["graph"]["color"] == "#5898d4"
    assert head["graph"]["lines"][0]["color"] == app.WORK_COLOR
    assert base["graph"]["curves"][0]["color"] == other["graph"]["color"]
    assert other["chips"] == [{"label": "side", "current": False, "kind": "branch"}]
    assert head["chips"][0] == {"label": "main | origin", "current": True, "kind": "branch"}
    assert head["chips"][1]["kind"] == "tag"
    assert len(head["chips"]) == 3 and head["more"] == ["v3", "v4"]
    await select(user, [other, head])
    user.find(marker="compare-button").click()
    await user.should_see(marker="viewer", retries=100)
    last = sessions.load()[0].last
    assert (last.old, last.new) == (main, side)


async def test_compare_commit_with_default_branch_base(user: User, monkeypatch, branched: Path) -> None:
    """Right-click a commit: compare it with where its branch left the
    default branch (the merge base). A commit already on the default branch
    is just told so; the working tree row has no merge base."""
    from nicegui.events import GenericEventArguments, handle_event

    from kigit_gui import kigit

    base = git(branched, "rev-parse", "main^")
    side = git(branched, "rev-parse", "side")
    main = git(branched, "rev-parse", "main")
    pairs = []

    async def fake_diff_html(board, a, b, out, silkscreen=False, source=False):
        pairs.append((a, b))
        out.write_text("<!doctype html>", encoding="utf-8")
        return []

    monkeypatch.setattr(kigit, "diff_html", fake_diff_html)
    await open_at(user, monkeypatch, str(branched))
    await user.should_see("5 commits on all branches", retries=50)
    rows = commit_table(user).rows
    local = rows[0]
    side_row = next(r for r in rows if r["hash"] == side)
    main_row = next(r for r in rows if r["hash"] == main)
    table = commit_table(user)

    def right_click(row: dict) -> None:
        with user.client:
            for listener in list(table._event_listeners.values()):  # noqa: SLF001
                if listener.type == "rowContextmenu":
                    handle_event(listener.handler, GenericEventArguments(sender=table, client=user.client,
                                                                         args=[{}, row, 0]))

    right_click(local)
    assert not marked(user, "menu-merge-base").enabled
    right_click(side_row)
    item = marked(user, "menu-merge-base")
    assert item.enabled
    assert marked(user, "menu-merge-base-text").text == "Compare with where it left origin/main"
    user.find(marker="menu-merge-base").click()
    for _ in range(100):
        if pairs:
            break
        await asyncio.sleep(0.1)
    assert pairs == [(base, side)]

    right_click(main_row)
    assert marked(user, "menu-merge-base").enabled
    user.find(marker="menu-merge-base").click()
    await user.should_see(f"{main_row['short']} is already in origin/main", retries=50)
    await asyncio.sleep(0.2)
    assert pairs == [(base, side)]


async def test_typed_revisions_keep_their_order(user: User, monkeypatch, branched: Path) -> None:
    """Old and New typed by hand: diverged ones stay as typed, whatever the
    list's order; an ancestor typed as New is still the old one."""
    from kigit_gui import kigit

    base, side, main = (git(branched, "rev-parse", r) for r in ("main^", "side", "main"))
    pairs = []

    async def fake_diff_html(board, a, b, out, silkscreen=False, source=False):
        pairs.append((a, b))
        return []

    monkeypatch.setattr(kigit, "diff_html", fake_diff_html)
    await open_at(user, monkeypatch, str(branched))
    await user.should_see("5 commits on all branches", retries=50)
    for old, new, want in ((side, main, (side, main)), (main, side, (main, side)), (main, base, (base, main))):
        user.find(kind=ui.input, content="Old").clear().type(old)
        user.find(kind=ui.input, content="New").clear().type(new)
        user.find("Find manually").click()
        for _ in range(100):
            if pairs:
                break
            await asyncio.sleep(0.05)
        assert pairs.pop() == want
        await asyncio.sleep(0.1)


async def test_branch_filter_and_reopen(user: User, monkeypatch, branched: Path) -> None:
    from kigit_gui import sessions

    await open_at(user, monkeypatch, str(branched))
    await user.should_see("5 commits on all branches", retries=50)
    box = marked(user, "branch-filter")
    assert list(box.options.values()) == ["All branches", "Current branch", "main", "side", "origin/main"]
    with user.client:
        box.value = [*box.value, "current"]
    await user.should_see("4 commits on the current branch", retries=50)
    assert box.value == ["current"]
    assert not any(r["subject"] == "Side work" for r in commit_table(user).rows)
    with user.client:
        box.value = [*box.value, "refs/heads/side"]
    await user.should_see("4 commits on side", retries=50)
    assert box.value == ["refs/heads/side"]
    rows = commit_table(user).rows
    assert rows[1]["subject"] == "Side work" and not any(r["head"] for r in rows)
    assert not rows[0]["graph"]["lines"]
    await select(user, rows[1:3])
    user.find(marker="compare-button").click()
    await user.should_see(marker="viewer", retries=100)
    assert sessions.load()[0].extra["branches"] == ["refs/heads/side"]
    await open_at(user, monkeypatch, str(branched))
    await user.should_see("4 commits on side", retries=50)
    box = marked(user, "branch-filter")
    assert box.value == ["refs/heads/side"]
    with user.client:
        box.value = [*box.value, "refs/remotes/origin/main"]
    await user.should_see("5 commits on side, origin/main", retries=50)
    with user.client:
        box.value = [*box.value, "all"]
    await user.should_see("5 commits on all branches", retries=50)
    assert box.value == ["all"]
    with user.client:
        box.value = ["refs/heads/main"]
    await user.should_see("4 commits on main", retries=50)
    with user.client:
        box.value = []
    await user.should_see("5 commits on all branches", retries=50)
    assert box.value == ["all"]


@pytest.mark.parametrize("keep_main", [False, True])
async def test_missing_saved_branch_warns(user: User, monkeypatch, branched: Path, keep_main: bool) -> None:
    from kigit_gui import notices, sessions

    await open_at(user, monkeypatch, str(branched))
    await user.should_see("5 commits on all branches", retries=50)
    picked = ["refs/heads/side"]
    if keep_main:
        picked.append("refs/heads/main")
    with user.client:
        marked(user, "branch-filter").value = picked
    await user.should_see("5 commits on side, main" if keep_main else "4 commits on side", retries=50)
    git(branched, "branch", "-D", "side")
    await open_at(user, monkeypatch, str(branched))
    await user.should_see("4 commits on main" if keep_main else "4 commits on all branches", retries=50)
    expected = ["refs/heads/main"] if keep_main else ["all"]
    assert marked(user, "branch-filter").value == expected
    assert marked(user, "branch-warning").visible
    assert any(n.level == "warning" and "Branch side no longer exists" in n.title for n in notices.items)
    assert sessions.load()[0].extra["branches"] == expected


def test_graph_clips_extra_lanes_and_cycles_colors() -> None:
    from kigit_gui.graph import Row

    row = Row(8, 8, ((8, 8, 8), (10, 10, 12)), ((8, 10, 12),), 11)
    cell = app.graph_cell(row, 11, 1, -1)
    assert cell["color"] == "#5898d4"
    assert "11 lanes" in cell["tip"]
    assert len(cell["curves"]) == 1  # the line from the dot continues to the edge
    assert len(cell["lines"]) == 2  # the extra lane through the row is skipped


async def test_review_merge_uses_first_parent(user: User, monkeypatch, branched: Path) -> None:
    from kigit_gui import sessions

    main = git(branched, "rev-parse", "main")
    git(branched, "merge", "-q", "--no-ff", "-m", "Merge side", "side")
    await open_at(user, monkeypatch, str(branched))
    await user.should_see("Pick two commits on the left", retries=50)
    merge = commit_table(user).rows[1]
    assert merge["merge"] and merge["parent"] == main
    await select(user, [merge])
    user.find(marker="review-button").click()
    await user.should_see(marker="review-summary", retries=100)
    last = sessions.load()[0].last
    assert (last.old, last.new) == (main, merge["hash"])


async def test_finds_project_one_level_down(user: User, monkeypatch) -> None:
    await open_at(user, monkeypatch, str(Path(PROJECT).parent))
    await user.should_see("Pick two commits on the left", retries=50)


async def test_compare_needs_two_and_opens_schematic(user: User, monkeypatch) -> None:
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    await select(user, [rows[1]])
    await user.should_see("pick one more")
    await select(user, [rows[1], rows[2]])
    user.find("Compare").click()
    await user.should_see(marker="viewer", retries=100)  # shown once the diff is ready
    frame = user.find(marker="viewer").elements.pop()
    assert frame.props["src"].endswith("#sch")


async def test_compare_puts_diverged_commits_in_list_order(user: User, monkeypatch, tmp_path: Path) -> None:
    """Two commits on diverged branches are compared older first, in the
    commit list's order (lower = older), whichever is clicked first."""
    import subprocess

    from kigit_gui import kigit

    project = make_fixture_repo(tmp_path / "repo")
    repo = project.parent

    def run(*args: str, date: str) -> None:
        env = dict(os.environ, GIT_AUTHOR_DATE=f"{date}T12:00:00", GIT_COMMITTER_DATE=f"{date}T12:00:00")
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)

    run("checkout", "-q", "-b", "side", "HEAD~1", date="2025-03-15")
    (repo / "README.md").write_text("Side change.\n", encoding="utf-8")
    run("add", "-A", date="2025-04-15")
    run("commit", "-q", "-m", "side: change README", date="2025-04-15")
    side = git(repo, "rev-parse", "HEAD")
    run("checkout", "-q", "main", date="2025-04-16")
    run("merge", "-q", "--no-ff", "-m", "merge side", "side", date="2025-05-01")
    main_only = git(repo, "rev-parse", "main^1")

    pairs = []
    saved = []

    async def fake_diff_html(board, a, b, out, silkscreen=False, source=False):
        pairs.append((a, b))
        out.write_text("<!doctype html>", encoding="utf-8")
        saved.append(app.CACHE / out.name)  # written to a temp folder, then moved here
        return []

    monkeypatch.setattr(kigit, "diff_html", fake_diff_html)
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    index = {r["hash"]: i for i, r in enumerate(rows)}
    assert side in index and main_only in index
    older, newer = (side, main_only) if index[side] > index[main_only] else (main_only, side)

    for order in ([main_only, side], [side, main_only]):
        before = len(pairs)
        await select(user, [next(r for r in rows if r["hash"] == h) for h in order])
        user.find("Compare").click()
        for _ in range(100):
            if len(pairs) > before:
                break
            await asyncio.sleep(0.1)
        assert len(pairs) > before
        assert pairs[-1] == (older, newer)  # older first: lower in the list
        saved[-1].unlink(missing_ok=True)  # so the next click diffs again


async def test_empty_folder_is_flagged(user: User, monkeypatch, tmp_path: Path) -> None:
    """Started outside a project: the landing page. Opening that folder on
    purpose: it says there's no project."""
    await open_at(user, monkeypatch, str(tmp_path))
    await user.should_see(marker="landing", retries=50)
    user.find(marker="open-button").click()
    await user.should_see("No KiCad project found", retries=50)


async def test_start_in_a_project_without_board_shows_landing(user: User, monkeypatch, tmp_path: Path) -> None:
    """A .kicad_pro without a board (like the kigit repo's test fixtures):
    nothing to open, so kigit gui starts on the landing page."""
    (tmp_path / "x.kicad_pro").write_text("{}", encoding="utf-8")
    await open_at(user, monkeypatch, str(tmp_path))
    await user.should_see(marker="landing", retries=50)
    user.find(marker="open-button").click()  # opened on purpose: it says why
    await user.should_see("Found a KiCad project, but no board file.", retries=50)


async def test_project_three_levels_down_is_not_found(user: User, monkeypatch, tmp_path: Path) -> None:
    deep = tmp_path / "a" / "b" / "c"
    deep.mkdir(parents=True)
    (deep / "x.kicad_pro").write_text("{}", encoding="utf-8")
    (deep / "x.kicad_pcb").write_text("(kicad_pcb)", encoding="utf-8")
    await open_at(user, monkeypatch, str(tmp_path))
    await user.should_see(marker="landing", retries=50)
    user.find(marker="open-button").click()
    await user.should_see("No KiCad project found", retries=50)


async def test_landing_page_recent_projects(user: User, monkeypatch, tmp_path: Path) -> None:
    """Opening a project lists it on the landing page; from there it opens
    again, or resumes the last comparison."""
    from kigit_gui import sessions

    monkeypatch.setattr(sessions, "path", lambda: tmp_path / "sessions.json")
    project = make_fixture_repo(tmp_path / "repo")
    empty = tmp_path / "empty"
    empty.mkdir()
    await open_at(user, monkeypatch, str(empty))
    await user.should_see(marker="landing-empty", retries=50)  # nothing opened yet

    # Open it, compare two commits: both remembered.
    user.find(marker="folder-input").clear().type(str(project))
    user.find(marker="open-button").click()
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    await select(user, [rows[1], rows[2]])
    user.find(marker="compare-button").click()
    viewer = marked(user, "viewer")
    for _ in range(100):
        if "/diffs/" in (viewer.props.get("src") or "") and sessions.load() and sessions.load()[0].last:
            break
        await asyncio.sleep(0.1)
    s = sessions.load()[0]
    assert s.name == "demo" and s.last.new_label == rows[1]["short"]

    # Home (the header's "kigit"): the project's card; Resume compares again.
    user.find(marker="home").click()
    await user.should_see(marker="session-card")
    await user.should_see(f"Last compared {rows[2]['short']} ↔ {rows[1]['short']}")
    viewer.props["src"] = ""
    user.find(marker="session-resume").click()
    for _ in range(100):
        if "/diffs/" in (viewer.props.get("src") or ""):
            break
        await asyncio.sleep(0.1)
    assert "/diffs/" in viewer.props["src"] and not marked(user, "landing").visible


async def test_landing_cards_show_board_pictures(user: User, monkeypatch, tmp_path: Path) -> None:
    """Opening a project takes a picture of its board (kigit --render) for
    its card on the landing page; once, until the board changes."""
    from kigit_gui import kigit, sessions

    monkeypatch.setattr(sessions, "path", lambda: tmp_path / "state" / "sessions.json")
    made = []

    async def fake_render(board: str, out: Path) -> None:
        made.append(board)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"\x89PNG\r\n\x1a\n")

    monkeypatch.setattr(kigit, "render", fake_render)
    project = make_fixture_repo(tmp_path / "repo")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    for _ in range(50):
        if made:
            break
        await asyncio.sleep(0.1)
    board = str(project / "demo.kicad_pcb")
    assert made == [board] and sessions.thumb_fresh(board)
    user.find(marker="home").click()
    await user.should_see(marker="session-thumb", retries=30)
    img = user.find(marker="session-thumb").elements.pop()
    assert img.source.startswith(f"/session-thumb/{sessions.thumb_key(board)}.png")
    assert made == [board]  # fresh: not made again
    from kigit_gui import app as gui_app
    response = await gui_app._session_thumb(f"{sessions.thumb_key(board)}.png")  # noqa: SLF001
    assert response.status_code == 200 and response.media_type == "image/png"
    assert (await gui_app._session_thumb("../../etc")).status_code == 404  # noqa: SLF001
    assert (await gui_app._session_thumb(f"{sessions.thumb_key(board)}.exe")).status_code == 404  # noqa: SLF001

    # With KiCad 8 there's no 3D render: kigit makes a 2D .svg instead, and
    # that's the picture (the older .png goes).
    svg = sessions.thumb(board).with_suffix(".svg")
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")
    sessions.thumb(board).with_suffix(".png").unlink()
    assert sessions.thumb(board) == svg and sessions.thumb_fresh(board)
    response = await gui_app._session_thumb(svg.name)  # noqa: SLF001
    assert response.status_code == 200 and response.media_type == "image/svg+xml"


async def test_shortcuts_list(user: User, monkeypatch) -> None:
    """The header's keyboard button (and "?") lists every shortcut, by area."""
    from kigit_gui import shortcuts

    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    user.find(marker="shortcuts-button").click()
    await user.should_see("Shortcuts")
    assert len(user.find(marker="shortcut-group").elements) == len(shortcuts.GROUPS)
    await user.should_see("Render stats")
    await user.should_see("Up to the parent sheet")


async def test_try_the_example_project(user: User, monkeypatch, tmp_path: Path) -> None:
    """The landing page's example button makes the example project (kigit
    example) in the app folder and opens it: its history, its reviews and
    its discussions."""
    from kigit_gui import sessions

    monkeypatch.setattr(sessions, "path", lambda: tmp_path / "state" / "sessions.json")
    empty = tmp_path / "empty"
    empty.mkdir()
    await open_at(user, monkeypatch, str(empty))
    await user.should_see(marker="landing", retries=50)
    user.find(marker="landing-example").click()
    await user.should_see("Pick two commits on the left", retries=100)
    rows = commit_table(user).rows
    assert rows[0]["hash"] == app.LOCAL and "uncommitted" in rows[0]["subject"]
    assert [r["subject"] for r in rows[1:3]] == ["Add design notes: reviews and discussions",
                                                 "Move the project into hardware/"]
    assert sum(r["reviewed"] for r in rows) == 2
    assert marked(user, "discussions-badge").text == "2"  # one needs attention, one done
    assert (tmp_path / "state" / "example" / "hardware" / "blinky.kicad_pcb").exists()


async def test_project_without_git_is_flagged(user: User, monkeypatch, tmp_path: Path) -> None:
    (tmp_path / "board").mkdir()
    (tmp_path / "board" / "x.kicad_pro").write_text("{}", encoding="utf-8")
    (tmp_path / "board" / "x.kicad_pcb").write_text("(kicad_pcb)", encoding="utf-8")
    await open_at(user, monkeypatch, str(tmp_path))
    await user.should_see("isn't in a git repository", retries=50)


async def test_several_projects_ask_which(user: User, monkeypatch, tmp_path: Path) -> None:
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        (tmp_path / name / f"{name}.kicad_pro").write_text("{}", encoding="utf-8")
        (tmp_path / name / f"{name}.kicad_pcb").write_text("(kicad_pcb)", encoding="utf-8")
    await open_at(user, monkeypatch, str(tmp_path))
    await user.should_see("2 KiCad projects found", retries=50)


async def test_find_only_board_or_schematic_commits(user: User, monkeypatch) -> None:
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    user.find("Only commits that changed a board or schematic").click()
    user.find("Find").click()
    await user.should_see("commits changed a board or schematic", retries=50)
    rows = commit_table(user).rows[1:]  # skip the working tree
    assert rows and all(r["pcb"] or r["sch"] for r in rows)


async def test_other_board_changes_are_flagged(user: User, monkeypatch) -> None:
    """A commit that changed only another board carries other_pcb, so its
    PCB badge is dimmed; older data without the new fields still loads."""
    from kigit_gui import kigit

    real = kigit.history

    async def fake_history(*args, **kwargs):
        h = await real(*args, **kwargs)
        c = h.commits[0]
        c.pcb, c.sch, c.other_pcb, c.other_sch = False, False, True, False
        return h

    monkeypatch.setattr(kigit, "history", fake_history)
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    first = rows[1]
    assert first["pcb"] is False and first["other_pcb"] is True and first["other_sch"] is False
    assert all(not r["other_pcb"] and not r["other_sch"] for r in rows[2:])
    assert rows[0]["other_pcb"] is False and rows[0]["other_sch"] is False
    c = kigit.Commit("h", "h", "2025-01-01", "a", "s", "", False, False)
    local = kigit.Local(False, False, False, [])
    assert (c.other_pcb, c.other_sch, local.other_pcb, local.other_sch) == (False,) * 4


async def test_history_limit_and_dates() -> None:
    """The CLI wrapper: limit, total and date range."""
    from kigit_gui import kigit

    h = await kigit.history(PROJECT, max_count=5)
    assert len(h.commits) == min(5, h.total) and h.total >= len(h.commits)
    everything = await kigit.history(PROJECT, max_count=0)
    assert len(everything.commits) == everything.total
    newest = everything.commits[0].date[:10]
    recent = await kigit.history(PROJECT, max_count=0, since=newest)
    assert 1 <= len(recent.commits) <= everything.total
    assert all(c.date[:10] >= newest for c in recent.commits)


async def test_diff_commits_manually(user: User, monkeypatch) -> None:
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    user.find("Diff commits manually").click()
    user.find(kind=ui.input, content="Old").type("HEAD~1")
    user.find(kind=ui.input, content="New").type("LOCAL")
    user.find("Find manually").click()
    await user.should_see(marker="viewer", retries=100)
    assert user.find(marker="viewer").elements.pop().props["src"].endswith("#sch")


async def test_diff_manually_reports_bad_commit(user: User, monkeypatch) -> None:
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    user.find("Diff commits manually").click()
    user.find(kind=ui.input, content="Old").type("no-such-commit")
    user.find(kind=ui.input, content="New").type("HEAD")
    user.find("Find manually").click()
    await user.should_see("unknown revision", retries=50)


async def test_diff_manually_needs_both(user: User, monkeypatch) -> None:
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    user.find("Diff commits manually").click()
    user.find(kind=ui.input, content="Old").type("HEAD")
    user.find("Find manually").click()
    await user.should_see("Enter both an old and a new commit")


async def test_include_silkscreen_checkbox(user: User, monkeypatch) -> None:
    """Off by default; when ticked, the compared page includes the silkscreen."""
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    box = user.find(marker="include-silkscreen").elements.pop()
    assert box.value is False
    rows = commit_table(user).rows

    async def compare() -> str:
        frame = next(e for e in user.client.elements.values() if e.tag == "iframe")  # hidden at first
        before = frame.props.get("src")
        await select(user, [rows[1], rows[-1]])
        user.find("Compare").click()
        for _ in range(100):  # until the viewer shows the new page
            if frame.props.get("src") != before:
                break
            await asyncio.sleep(0.1)
        src = frame.props["src"]
        return (app.CACHE / src.split("/diffs/")[1].split("?")[0]).read_text(encoding="utf-8")

    assert '"silk":null' in await compare()
    box.value = True
    page = await compare()
    assert '"silk":[' in page


async def test_include_source_checkbox(user: User, monkeypatch) -> None:
    """Off by default; when ticked, the page has the changed items' file text."""
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    box = user.find(marker="include-source").elements.pop()
    assert box.value is False
    rows = commit_table(user).rows

    async def compare() -> str:
        frame = next(e for e in user.client.elements.values() if e.tag == "iframe")  # hidden at first
        before = frame.props.get("src")
        await select(user, [rows[1], rows[-1]])
        user.find("Compare").click()
        for _ in range(100):  # until the viewer shows the new page
            if frame.props.get("src") != before:
                break
            await asyncio.sleep(0.1)
        src = frame.props["src"]
        return (app.CACHE / src.split("/diffs/")[1].split("?")[0]).read_text(encoding="utf-8")

    assert '"src":[' not in await compare()
    box.value = True
    page = await compare()
    assert '"src":[{' in page
    assert "demo.kicad_pcb" in page


def emit(user: User, event: str, args) -> None:
    """Sends a page event (emitEvent in the browser), e.g. what the viewer
    reports as pinned."""
    from nicegui.events import GenericEventArguments, handle_event

    with user.client:
        for listener in list(user.client.layout._event_listeners.values()):  # noqa: SLF001
            if listener.type == event:  # handle_event: async handlers run too, as in the app
                handle_event(listener.handler, GenericEventArguments(sender=user.client.layout, client=user.client,
                                                                     args=args))


async def test_review_a_commit(user: User, monkeypatch, tmp_path: Path) -> None:
    """Review one commit: it's diffed against its parent, notes point at what's
    pinned in the viewer, and Write puts it in <project>/reviews/."""
    from kigit_gui import review

    project = make_fixture_repo(tmp_path / "repo")  # its own repo: this test writes files
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    v2 = next(r for r in rows if r["subject"].startswith("v2"))
    docs = next(r for r in rows if r["subject"] == "docs only")
    assert v2["parent"] == docs["hash"] and not v2["reviewed"]

    await select(user, [rows[0]])  # the working tree can't be reviewed (yet)
    assert not user.find(marker="review-button").elements.pop().enabled
    await select(user, [v2])
    user.find(marker="review-button").click()
    await user.should_see(marker="viewer", retries=100)
    assert user.find(marker="review-panel").elements.pop().value  # the drawer is open
    src = user.find(marker="viewer").elements.pop().props["src"]
    page = (app.CACHE / src.split("/diffs/")[1].split("?")[0]).read_text(encoding="utf-8")
    assert docs["short"] in page and v2["short"] in page  # its parent .. it

    # Nothing is written until there's something to keep.
    assert not list((project / "reviews").glob("*.md"))  # no review written (activity/ is there: you compared)
    user.find(marker="review-summary").type("Rev B feedback.")
    # What the viewer reports when C1 is pinned (pcb.js tellPinned).
    seen = {"old": docs["hash"], "new": v2["hash"], "side": "new"}
    emit(user, "kigit_pinned", {"tab": "pcb", "kind": "footprint", "name": "C1", "seen": seen})
    await user.should_see("Footprint C1")
    user.find(marker="review-add-note").click()
    user.find(marker="review-note-title").type("Added C1")
    user.find(marker="review-note-body").type("Decoupling for U1.")

    # Nothing is written until Write.
    await user.should_see("Unsaved changes")
    await asyncio.sleep(0.3)
    assert not list((project / "reviews").glob("*.md"))  # no review written (activity/ is there: you compared)
    await user.should_see("Not written yet")  # the note
    user.find(marker="review-write").click()
    await user.should_see("Written to reviews/")
    assert not user.find(marker="review-write").elements.pop().enabled
    times = user.find(marker="review-note-times").elements.pop()
    assert times.text.startswith("Written 20") and "edited" not in times.text
    user.find(marker="review-note-body").type(" Plus bulk.")
    user.find(marker="review-write").click()
    for _ in range(20):
        if "edited" in times.text:
            break
        await asyncio.sleep(0.05)
    assert " · edited 20" in times.text
    r = review.load(review.all_reviews(project)[v2["hash"]])
    assert (r.parent, r.summary) == (docs["hash"], "Rev B feedback.")
    assert [(n.title, n.body, n.anchor) for n in r.notes] == [
        ("Added C1", "Decoupling for U1. Plus bulk.", review.Anchor("pcb", "footprint", "C1", review.Seen(**seen)))]
    assert r.notes[0].created and r.notes[0].edited
    assert next(x for x in commit_table(user).rows if x["hash"] == v2["hash"])["reviewed"]
    assert (r.date, r.author) == (v2["date"], "kigit tests")
    await user.should_see(f"ID {r.id}")
    assert f"[{r.id}]({r.id}.md)" in (project / "reviews" / "index.md").read_text(encoding="utf-8")

    # Something this commit removed is marked so.
    emit(user, "kigit_pinned", {"tab": "sch", "kind": "part", "name": "R9", "seen": {**seen, "side": "old"}})
    await user.should_see("Part R9 · removed")


async def test_add_a_link(user: User, monkeypatch, tmp_path: Path) -> None:
    """The link button asks for an address and puts a Markdown link around
    the selected text."""
    import re as regex

    project = make_fixture_repo(tmp_path / "repo")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    v2 = next(r for r in commit_table(user).rows if r["subject"].startswith("v2"))
    await select(user, [v2])
    user.find(marker="review-button").click()
    await user.should_see(marker="review-summary", retries=100)
    user.find(marker="review-summary").type("See the datasheet for limits.")
    user.javascript_rules[regex.compile(r"window\.kigitSelection")] = lambda _: [8, 17]  # "datasheet"
    user.find(marker="review-summary-link").click()
    await user.should_see(marker="link-url")
    assert user.find(marker="link-text").elements.pop().value == "datasheet"
    user.find(marker="link-url").type("ti.com/lit/ds/tps62130.pdf")
    user.find(marker="link-add").click()
    await user.should_not_see(marker="link-url")
    box = user.find(marker="review-summary").elements.pop()
    assert box.value == "See the [datasheet](https://ti.com/lit/ds/tps62130.pdf) for limits."
    await user.should_see("Unsaved changes")


async def test_markdown_editor(user: User, monkeypatch, tmp_path: Path) -> None:
    """The review's text boxes are Markdown editors like GitHub's: Write and
    Preview, a toolbar, and files added by paste, drop or click: stored in
    reviews/assets/ and served back (pictures shown, others downloaded)."""
    from starlette.requests import Request

    from kigit_gui import review_panel

    project = make_fixture_repo(tmp_path / "repo")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    v2 = next(r for r in commit_table(user).rows if r["subject"].startswith("v2"))
    await select(user, [v2])
    user.find(marker="review-button").click()
    await user.should_see(marker="review-summary", retries=100)
    for action in ("heading", "bold", "italic", "quote", "code", "link", "bullets", "numbers", "tasks"):
        button = marked(user, f"review-summary-{action}")
        assert action == "link" or button.props.get("data-md") == action  # the page formats those
    await user.should_see("Paste, drop, or click to add files")

    # Preview renders what's written; Write goes back to the text.
    user.find(marker="review-summary").type("**Rev B** and $x^2$")
    user.find(marker="review-summary-preview").click()
    rendered = marked(user, "review-summary-rendered")
    assert rendered.visible and "<strong>Rev B</strong>" in rendered.content and "<math" in rendered.content
    assert not marked(user, "review-summary").visible
    user.find(marker="review-summary-write").click()
    assert marked(user, "review-summary").visible and not rendered.visible

    # The upload route (what the page calls with a dropped file).
    key = marked(user, "review-summary-editor").props["data-key"]

    async def post(body: bytes, name: str, mime: str):
        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}
        headers = [(b"content-type", mime.encode()), (b"x-filename", name.encode())]
        scope = {"type": "http", "method": "POST", "path": "/", "headers": headers, "query_string": b""}
        return await review_panel._upload(key, Request(scope, receive))  # noqa: SLF001

    r = await post(b"%PDF-1.7", "data%20sheet.pdf", "application/pdf")
    got = json.loads(r.body)
    assert got["markdown"] == f"[data sheet.pdf]({got['path']})"
    assert (project / "reviews" / got["path"]).read_bytes() == b"%PDF-1.7"
    served = await review_panel._image(key, got["path"].split("/")[1])  # noqa: SLF001
    assert served.media_type == "application/pdf"
    r = await post(b"MZ\x90", "tool.exe", "application/octet-stream")
    exe = json.loads(r.body)["path"]
    served = await review_panel._image(key, exe.split("/")[1])  # noqa: SLF001
    assert served.media_type == "application/octet-stream" and "attachment" in served.headers["content-disposition"]
    assert (await post(b"", "empty.txt", "text/plain")).status_code == 400
    assert (await review_panel._image(key, "../review.md")).status_code == 404  # noqa: SLF001


async def test_emptied_review_loses_its_mark(user: User, monkeypatch, tmp_path: Path) -> None:
    """A review emptied of everything and written is removed, so the commit
    list doesn't mark the commit as reviewed; an empty file already there
    doesn't mark it either."""
    from kigit_gui import review

    project = make_fixture_repo(tmp_path / "repo")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    v2 = next(r for r in commit_table(user).rows if r["subject"].startswith("v2"))
    await select(user, [v2])
    user.find(marker="review-button").click()
    await user.should_see(marker="review-summary", retries=100)
    user.find(marker="review-summary").type("Worth a look.")
    user.find(marker="review-write").click()
    row = lambda: next(r for r in commit_table(user).rows if r["hash"] == v2["hash"])  # noqa: E731
    for _ in range(30):
        if row()["reviewed"]:
            break
        await asyncio.sleep(0.1)
    assert row()["reviewed"] and v2["hash"] in review.all_reviews(project)

    with user.client:
        marked(user, "review-summary").value = ""  # everything deleted
    user.find(marker="review-write").click()
    await user.should_see("Nothing left in the review")
    assert not row()["reviewed"] and v2["hash"] not in review.all_reviews(project)
    assert v2["hash"] not in (project / "reviews" / "index.md").read_text(encoding="utf-8")

    # An empty review file from before this fix: no mark.
    review.save(project, review.Review(commit=v2["hash"], parent=v2["parent"], subject=v2["subject"]))
    assert v2["hash"] not in review.reviewed_commits(project)


async def test_unwritten_review_is_kept_as_a_draft(user: User, monkeypatch, tmp_path: Path) -> None:
    """Switching to another commit without writing keeps the edits for later."""
    project = make_fixture_repo(tmp_path / "repo")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    v2 = next(r for r in rows if r["subject"].startswith("v2"))
    moved = next(r for r in rows if r["subject"] == "move project folder")

    async def review(row: dict) -> None:
        frame = next(e for e in user.client.elements.values() if e.tag == "iframe")  # hidden at first
        before = frame.props.get("src")
        await select(user, [row])
        user.find(marker="review-button").click()
        for _ in range(100):  # until the viewer shows the new page
            if frame.props.get("src") != before:
                break
            await asyncio.sleep(0.1)

    await review(v2)
    user.find(marker="review-summary").type("Half a thought")
    await review(moved)
    await user.should_see("unwritten draft: " + v2["short"])
    assert not list((project / "reviews").glob("*.md"))  # no review written (activity/ is there: you compared)
    await review(v2)
    await user.should_see("Unsaved changes")
    await user.should_see("Half a thought")  # shown as rendered text
    user.find(marker="review-write").click()
    await user.should_see("Written to reviews/")


def marked(user: User, marker: str):
    """The element with this marker, shown or not (find() skips hidden ones)."""
    return next(e for e in user.client.elements.values() if marker in e._markers)  # noqa: SLF001


def split_of(user: User):
    return marked(user, "dock-grip").parent_slot.parent


def git(repo: Path, *args: str) -> str:
    import subprocess
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


async def test_review_of_an_amended_commit_is_moved(user: User, monkeypatch, tmp_path: Path) -> None:
    """After an amend (or rebase) the review's commit is on no branch; the
    GUI says so and moves it to the commit it became."""
    from kigit_gui import review

    project = make_fixture_repo(tmp_path / "repo")
    old, parent = git(project, "rev-parse", "HEAD"), git(project, "rev-parse", "HEAD~1")
    seen = review.Seen(parent, old, "new")
    path = review.save(project, review.Review(commit=old, parent=parent, subject="move project folder",
                                              notes=[review.Note(title="Why", anchor=review.Anchor(
                                                  "pcb", "net", "GND", seen))]))
    git(project, "commit", "-q", "--amend", "-m", "move the project folder")
    new = git(project, "rev-parse", "HEAD")

    await open_at(user, monkeypatch, str(project))
    await user.should_see("1 review is of commits on no branch any more", retries=50)
    user.find(marker="fix-strays").click()
    await user.should_see("Reviews of rewritten commits")
    user.find(marker="stray-ok").click()
    await user.should_see("Moved 1 review")
    r = review.load(path)
    assert (r.commit, r.parent, r.subject) == (new, parent, "move the project folder")
    assert r.notes[0].anchor.seen == review.Seen(parent, new, "new")
    assert next(x for x in commit_table(user).rows if x["hash"] == new)["reviewed"]
    assert not marked(user, "stray-bar").visible


async def test_reviews_of_squashed_commits_are_brought_in(user: User, monkeypatch, tmp_path: Path) -> None:
    """A squash makes one new commit: its review takes in the old commits'
    reviews (ticked when its message names them), and Write removes their files."""
    from kigit_gui import review

    project = make_fixture_repo(tmp_path / "repo")
    files = []
    for rev, title in (("HEAD", "Moved folder"), ("HEAD~1", "Added C1")):
        files.append(review.save(project, review.Review(
            commit=git(project, "rev-parse", rev), subject=git(project, "log", "-1", "--format=%s", rev),
            notes=[review.Note(title=title)])))
    git(project, "reset", "-q", "--soft", "HEAD~2")
    git(project, "commit", "-q", "-m", "Board rev B\n\n* v2: add C1, move R2, widen a track\n* move project folder")
    head = git(project, "rev-parse", "HEAD")

    await open_at(user, monkeypatch, str(project))
    await user.should_see("2 reviews are of commits on no branch any more", retries=50)
    row = next(x for x in commit_table(user).rows if x["hash"] == head)
    await select(user, [row])
    user.find(marker="review-button").click()
    await user.should_see(marker="review-bring-in", retries=100)
    user.find(marker="review-bring-in").click()
    await user.should_see(marker="bring-in-ok")
    assert all(b.value for b in user.find(marker="bring-in-pick").elements)  # both named in the message
    user.find(marker="bring-in-ok").click()
    await user.should_see("Unsaved changes")
    assert all(f.exists() for f in files)  # nothing changes until Write
    user.find(marker="review-write").click()
    await user.should_see("Written to reviews/")
    assert list(review.all_reviews(project)) == [head]
    r = review.load(review.all_reviews(project)[head])
    assert sorted(n.title for n in r.notes) == ["Added C1", "Moved folder"]
    assert not any(f.exists() for f in files)
    for _ in range(50):
        if not marked(user, "stray-bar").visible:
            break
        await asyncio.sleep(0.1)
    assert not marked(user, "stray-bar").visible


async def test_note_tags_dropdown(user: User, monkeypatch, tmp_path: Path) -> None:
    """A note's tags come from a dropdown of the built-in and the project's
    tags; a typed one is tidied into a single word."""
    from kigit_gui import review

    project = make_fixture_repo(tmp_path / "repo")
    head = git(project, "rev-parse", "HEAD")
    review.save(project, review.Review(commit=head, notes=[review.Note(title="Old", tags=["thermal"])]))
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    v2 = next(r for r in commit_table(user).rows if r["subject"].startswith("v2"))
    await select(user, [v2])
    user.find(marker="review-button").click()
    await user.should_see(marker="review-add-note", retries=100)
    user.find(marker="review-add-note").click()
    tags = user.find(marker="review-note-tags").elements.pop()
    assert tags.options[:4] == review.TAGS and "thermal" in tags.options  # used elsewhere in the project
    with user.client:
        tags.value = ["reason", "Needs Review"]  # as if picked, and typed + Enter
    assert tags.value == ["reason", "needs-review"]
    user.find(marker="review-write").click()
    await user.should_see("Written to reviews/")
    r = review.load(review.all_reviews(project)[v2["hash"]])
    assert r.notes[0].tags == ["reason", "needs-review"]


async def test_3d_view_of_a_commit(user: User, monkeypatch) -> None:
    """3D on one commit: kigit --3d makes the model, the viewer shows it,
    and the same commit again comes from the cache."""
    from kigit_gui import kigit

    calls = []

    async def fake_board3d(project: str, rev: str, out: Path) -> list[str]:
        calls.append(rev)
        out.write_bytes(b"glTF")
        return []

    monkeypatch.setattr(kigit, "board3d", fake_board3d)
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    button = user.find(marker="view3d-button").elements.pop()
    assert not button.enabled
    await select(user, [rows[1], rows[2]])
    assert button.enabled  # several side by side, too
    await select(user, [rows[1]])
    assert button.enabled
    frame = next(e for e in user.client.elements.values() if e.tag == "iframe")
    for _ in range(2):
        user.find(marker="view3d-button").click()
        for _ in range(50):
            if "/board3d/" in (frame.props.get("src") or ""):
                break
            await asyncio.sleep(0.1)
    assert "/board3d/" in frame.props["src"] and rows[1]["short"] in frame.props["src"]
    assert calls == [rows[1]["hash"]]  # made once


async def test_3d_side_by_side(user: User, monkeypatch) -> None:
    """Up to four commits in 3D side by side, oldest first, made at once;
    Compare still wants exactly two."""
    from kigit_gui import kigit

    calls = []

    async def fake_board3d(project: str, rev: str, out: Path) -> list[str]:
        calls.append(rev)
        out.write_bytes(b"glTF")
        return []

    monkeypatch.setattr(kigit, "board3d", fake_board3d)
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    await select(user, rows[1:5])  # four commits, newest first in the list
    assert user.find(marker="view3d-button").elements.pop().enabled
    compare = next(e for e in user.client.elements.values() if isinstance(e, ui.button) and e.text == "Compare")
    assert not compare.enabled
    await select(user, rows[0:5])  # five: the four last picked are kept
    assert len(commit_table(user).selected) == app.MAX_3D
    await select(user, rows[1:4])
    user.find(marker="view3d-button").click()
    frame = next(e for e in user.client.elements.values() if e.tag == "iframe")
    for _ in range(50):
        if "/board3d-grid" in (frame.props.get("src") or ""):
            break
        await asyncio.sleep(0.1)
    src = frame.props["src"]
    assert src.startswith("/board3d-grid?") and src.count("b=") == 3
    assert sorted(calls) == sorted(r["hash"] for r in rows[1:4])
    # Oldest first: the lowest row in the list comes first.
    assert src.index(rows[3]["short"]) < src.index(rows[2]["short"]) < src.index(rows[1]["short"])


async def test_3d_dock_beside_a_comparison(user: User, monkeypatch) -> None:
    """While comparing, the 3D dock shows the new board beside it, or the
    old one, or both (oldest first); it goes when the comparison does."""
    from kigit_gui import kigit

    calls = []

    async def fake_board3d(project: str, rev: str, out: Path) -> list[str]:
        calls.append(rev)
        out.write_bytes(b"glTF")
        return []

    monkeypatch.setattr(kigit, "board3d", fake_board3d)
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    old, new = rows[3], rows[1]
    dock_button = marked(user, "dock-button")
    assert not dock_button.visible  # nothing compared yet
    await select(user, [new, old])  # picked newest first: still old .. new
    user.find(marker="compare-button").click()
    await user.should_see(marker="viewer", retries=100)
    for _ in range(100):
        if dock_button.visible:
            break
        await asyncio.sleep(0.1)
    assert dock_button.visible

    dock_frame = marked(user, "dock-viewer")

    async def dock_src(part: str) -> str:
        for _ in range(50):
            if part in (dock_frame.props.get("src") or ""):
                break
            await asyncio.sleep(0.1)
        return dock_frame.props["src"]

    user.find(marker="dock-button").click()
    src = await dock_src("/board3d/")
    assert new["short"] in src and calls == [new["hash"]]
    assert "/diffs/" in user.find(marker="viewer").elements.pop().props["src"]  # the comparison stays
    with user.client:
        marked(user, "dock-side").value = "both"
    src = await dock_src("/board3d-grid")
    assert src.index(old["short"]) < src.index(new["short"])  # oldest first
    assert sorted(calls) == sorted([new["hash"], old["hash"]])  # each made once

    # Below the comparison instead of beside it, and back.
    place = marked(user, "dock-place")
    user.find(marker="dock-place").click()
    assert "below" in marked(user, "dock-grip").parent_slot.parent.classes and place.text == ""
    user.find(marker="dock-place").click()
    assert "below" not in marked(user, "dock-grip").parent_slot.parent.classes

    # Folded to its bar and back: the 3D page stays loaded meanwhile.
    loaded = dock_frame.props["src"]
    assert loaded.endswith("&dock=1")  # the page leaves its own new-tab button out
    user.find(marker="dock-fold").click()
    assert "folded" in split_of(user).classes and dock_frame.props["src"] == loaded
    assert not marked(user, "dock-place").visible
    user.find(marker="dock-fold").click()
    assert "folded" not in split_of(user).classes and marked(user, "dock-place").visible

    # In another tab: the dock shrinks to its bar; the tab gets what the
    # dock would show; closing the tab (kigit_dock_back) brings it back.
    from nicegui.events import GenericEventArguments

    def popout_click(opened: bool) -> None:
        button = marked(user, "dock-popout")
        with user.client:
            for listener in list(button._event_listeners.values()):  # noqa: SLF001
                if listener.type == "click":
                    listener.handler(GenericEventArguments(sender=button, client=user.client, args=opened))

    split = marked(user, "dock-grip").parent_slot.parent
    popout_click(False)  # blocked by the browser: stays docked
    assert "popped" not in split.classes
    popout_click(True)
    assert "popped" in split.classes and marked(user, "dock-bring-back").visible
    assert dock_frame.props["src"] == "about:blank"
    with user.client:
        marked(user, "dock-side").value = "new"  # still works while it's out
    await asyncio.sleep(0.3)
    assert dock_frame.props["src"] == "about:blank"  # the other tab shows it, not the dock
    with user.client:  # the page's emitEvent("kigit_dock_back"); its handler is async
        for listener in list(user.client.layout._event_listeners.values()):  # noqa: SLF001
            if listener.type == "kigit_dock_back":
                await listener.handler(None)
    src = await dock_src("/board3d/")
    assert "popped" not in split.classes and new["short"] in src

    # Showing a commit in 3D on its own: no comparison, no dock.
    await select(user, [new])
    user.find(marker="view3d-button").click()
    for _ in range(50):
        if not dock_button.visible:
            break
        await asyncio.sleep(0.1)
    assert not dock_button.visible and not marked(user, "dock-grip").visible


async def test_3d_diff_beta(user: User, monkeypatch) -> None:
    """The 3D diff (beta) is its own button, shown while comparing: it makes
    both boards' models and the comparison data, then its page shows them."""
    from kigit_gui import board3d_diff, kigit

    calls, data = [], []

    async def fake_board3d(project: str, rev: str, out: Path) -> list[str]:
        calls.append(rev)
        out.write_bytes(b"glTF")
        return []

    async def fake_diff_json(project: str, old: str, new: str, out: Path) -> None:
        data.append((old, new))
        out.write_text('{"footprints": [], "items": []}', encoding="utf-8")

    monkeypatch.setattr(kigit, "board3d", fake_board3d)
    monkeypatch.setattr(kigit, "diff_json", fake_diff_json)
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    old, new = rows[3], rows[1]
    button = marked(user, "diff3d-button")
    assert not button.visible
    await select(user, [new, old])
    user.find(marker="compare-button").click()
    await user.should_see(marker="viewer", retries=100)
    for _ in range(100):
        if button.visible:
            break
        await asyncio.sleep(0.1)
    assert button.visible
    before = set(board3d_diff.jobs)
    user.find(marker="diff3d-button").click()
    for _ in range(100):
        new_jobs = [board3d_diff.jobs[k] for k in set(board3d_diff.jobs) - before]
        if new_jobs and new_jobs[0].done:
            break
        await asyncio.sleep(0.1)
    job = new_jobs[0]
    assert job.done and not job.error
    assert sorted(calls) == sorted([old["hash"], new["hash"]]) and data == [(old["hash"], new["hash"])]
    assert new["short"] in job.title and old["short"] in job.title
    page = board3d_diff.page(job)
    assert "beta" in page and f"/diffs/{job.new_glb}" in page and f"/diffs/{job.diff_json}" in page
    assert "UNMASKED_RENDERER_WEBGL" in page  # the graphics check
    assert "statsTable" in page and "kigit3dStats" in page  # render stats (S)


async def test_bom_page(user: User, monkeypatch) -> None:
    """BOM: the working tree's bill of materials (kigit bom) in a new tab,
    or the one commit ticked."""
    from kigit_gui import bom

    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    before = set(bom.jobs)
    user.find(marker="bom-button").click()
    for _ in range(100):
        made = [bom.jobs[k] for k in set(bom.jobs) - before]
        if made:
            break
        await asyncio.sleep(0.1)
    job = made[0]
    assert "working tree" in job.title and job.data["summary"]["parts"] > 0
    assert all("links" in line for line in job.data["lines"])
    board = json.loads((app.CACHE / job.board_json).read_text(encoding="utf-8"))  # the 2D board
    assert any(it["k"] == "p" and it.get("ref") for it in board["items"])
    for _ in range(100):  # the 3D model: no KiCad in the tests, so it fails, said on the page
        if job.model_ready or job.model_error:
            break
        await asyncio.sleep(0.1)
    assert job.model_error and not job.model_ready

    # Writing part numbers into the schematic, then undoing it: through the
    # page's own routes.
    class Req:
        def __init__(self, body):
            self.body = body

        async def json(self):
            return self.body

    key = next(k for k, j in bom.jobs.items() if j is job)
    sch = Path(job.board).with_suffix(".kicad_sch")
    original = sch.read_bytes()
    line = next(l for l in job.data["lines"] if l["refs"][0].startswith("R"))
    lkey = bom.line_key(line)
    await bom._set_draft(key, Req({"key": lkey, "field": "MPN", "value": "RC0603FR-071KL"}))
    assert bom.load_drafts(job.board)["drafts"][lkey]["MPN"] == "RC0603FR-071KL"
    refused = await bom._write(key, Req({"cells": [{"key": lkey, "field": "Value", "value": "2k"}]}))
    assert refused.status_code == 409 and sch.read_bytes() == original  # KiCad's own field: nothing written
    done = await bom._write(key, Req({"cells": [{"key": lkey, "field": "MPN", "value": "RC0603FR-071KL"}]}))
    assert done.status_code == 200
    body = json.loads(done.body)
    assert body["result"]["fields"] == len(line["refs"])
    assert any(l["mpn"] == "RC0603FR-071KL" for l in body["data"]["lines"])
    assert lkey not in body["drafts"]["drafts"]  # written: no longer a draft
    assert sch.read_bytes() != original
    undone = await bom._undo(key)
    assert undone.status_code == 200 and sch.read_bytes() == original
    bom.drafts_path(job.board).unlink(missing_ok=True)  # the fixture project is shared: tidy up
    shutil.rmtree(Path(job.board).parent / ".kigit" / "bom-backup", ignore_errors=True)

    rows = commit_table(user).rows
    await select(user, [rows[1]])
    before = set(bom.jobs)
    user.find(marker="bom-button").click()
    for _ in range(100):
        made = [bom.jobs[k] for k in set(bom.jobs) - before]
        if made:
            break
        await asyncio.sleep(0.1)
    assert rows[1]["short"] in made[0].title
    assert made[0].data["meta"]["rev"]["hash"] == rows[1]["hash"]
    commit_key = next(k for k, j in bom.jobs.items() if j is made[0])
    assert (await bom._write(commit_key, Req({"cells": []}))).status_code == 400  # a commit's BOM: not written


async def test_3d_build_shows_progress(user: User, monkeypatch, tmp_path: Path) -> None:
    """kicad-cli reports no progress: the GUI shows time against the board's
    last build, and remembers this one."""
    from kigit_gui import buildtime, kigit

    monkeypatch.setattr(buildtime, "FILE", tmp_path / "times.json")
    monkeypatch.setattr(buildtime, "MIN_SECONDS", 0.5)
    release = asyncio.Event()

    async def slow_board3d(project: str, rev: str, out: Path) -> list[str]:
        await release.wait()
        out.write_bytes(b"glTF")
        return []

    monkeypatch.setattr(kigit, "board3d", slow_board3d)
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    await select(user, [commit_table(user).rows[1]])
    user.find(marker="view3d-button").click()
    await user.should_see("so far · the first build of this board", retries=30)
    assert "indeterminate" in marked(user, "build-progress").props  # no estimate yet
    await asyncio.sleep(0.6)
    release.set()
    for _ in range(50):
        if not marked(user, "build-progress").visible:
            break
        await asyncio.sleep(0.1)
    assert not marked(user, "build-progress").visible
    assert (tmp_path / "times.json").exists()  # remembered for next time


async def test_missing_parts_in_notifications(user: User, monkeypatch) -> None:
    """Parts without a 3D model: a red "!" on the bell, and the list in the
    notification centre."""
    from kigit_gui import kigit, notices

    notices.clear()

    async def fake_board3d(project: str, rev: str, out: Path) -> kigit.Made3d:
        out.write_bytes(b"glTF")
        return kigit.Made3d(["2 parts have no 3D model: KiCad couldn't find the file (the log lists them)"],
                            [("U405", "/Users/pico/x.step"), ("J1", "${KIPRJMOD}/3d/usb.wrl")])

    monkeypatch.setattr(kigit, "board3d", fake_board3d)
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    badge = marked(user, "notices-badge")
    assert not badge.visible
    await select(user, [commit_table(user).rows[1]])
    user.find(marker="view3d-button").click()
    for _ in range(50):
        if badge.visible:
            break
        await asyncio.sleep(0.1)
    assert badge.visible  # the red "!"
    assert notices.items[0].rows == [("U405", "/Users/pico/x.step"), ("J1", "${KIPRJMOD}/3d/usb.wrl")]
    user.find(marker="notices-button").click()
    await user.should_see("2 parts without a 3D model")
    table = user.find(marker="notice-table").elements.pop()
    assert "U405" in table.content and "/Users/pico/x.step" in table.content
    for _ in range(30):
        if not badge.visible:
            break
        await asyncio.sleep(0.1)
    assert not badge.visible  # read


async def test_3d_view_without_kicad(user: User, monkeypatch) -> None:
    from kigit_gui import kigit

    async def no_kicad(project: str, rev: str, out: Path) -> list[str]:
        raise kigit.KigitError("the 3D view needs KiCad's kicad-cli (KiCad 8 or newer), which wasn't found.")

    monkeypatch.setattr(kigit, "board3d", no_kicad)
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    await select(user, [commit_table(user).rows[1]])
    user.find(marker="view3d-button").click()
    await user.should_see("Couldn't make the 3D board.")
    await user.should_see("which wasn't found")
    assert user.find(marker="view3d-button").elements.pop().enabled  # can try again


async def test_discussion_from_request_to_accepted(user: User, monkeypatch, tmp_path: Path) -> None:
    """PR-style review: ask for attention on something in a commit's review;
    it shows in the header and the commit list, people reply, mark it done,
    and it's accepted. Everything goes to reviews/threads/ as it's sent."""
    from kigit_gui import threads

    project = make_fixture_repo(tmp_path / "repo")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    badge = marked(user, "discussions-badge")
    assert not badge.visible
    v2 = next(r for r in commit_table(user).rows if r["subject"].startswith("v2"))
    await select(user, [v2])
    user.find(marker="review-button").click()
    await user.should_see(marker="review-request", retries=100)
    emit(user, "kigit_pinned", {"tab": "pcb", "kind": "footprint", "name": "C1"})
    user.find(marker="review-request").click()
    await user.should_see("About Footprint C1")
    user.find(marker="request-title").type("C1 too close to U1")
    user.find(marker="request-body").type("Move it 1 mm.")
    user.find(marker="request-go").click()
    await user.should_see("Asked for attention: C1 too close to U1")

    t = threads.all_threads(project)[0]
    assert (t.title, t.status, t.commit, t.by, t.anchor.name) == ("C1 too close to U1", "open", v2["hash"], "kigit tests", "C1")
    assert badge.visible and badge.text == "1"
    assert next(r for r in commit_table(user).rows if r["hash"] == v2["hash"])["thread"] == "open"
    await user.should_see(marker="review-discussion")  # in this commit's review too

    # Reviewing another commit (where the fix would go): still listed there.
    moved = next(r for r in commit_table(user).rows if r["subject"] == "move project folder")
    await select(user, [moved])
    user.find(marker="review-button").click()
    await user.should_see(marker="review-discussions-carried", retries=100)
    await select(user, [v2])
    user.find(marker="review-button").click()
    await user.should_see(marker="review-discussions-here", retries=100)

    # The list, then the chat: a reply, done, accepted.
    user.find(marker="discussions-button").click()
    await user.should_see(marker="discussion-row")
    user.find(marker="discussion-row").click()
    await user.should_see(marker="discussion-title")
    user.find(marker="discussion-reply").type("Moved it.")
    user.find(marker="discussion-done").click()
    await user.should_see(marker="discussion-accept")
    assert threads.all_threads(project)[0].status == "done"
    user.find(marker="discussion-accept").click()
    await user.should_see(marker="status-accepted")
    t = threads.all_threads(project)[0]
    assert t.status == "accepted" and [m.kind for m in t.messages] == ["comment", "done", "accepted"]
    assert t.messages[1].text == "Moved it." and t.messages[1].head == git(project, "rev-parse", "HEAD")
    for _ in range(30):
        if not badge.visible:
            break
        await asyncio.sleep(0.1)
    assert not badge.visible  # nothing active


async def test_discussion_commit_links_compare_and_show(user: User, monkeypatch, tmp_path: Path) -> None:
    """A discussion's commit hashes are links: one compares the commit it was
    opened on with that commit and shows its anchor; the opening commit's
    own link compares it with HEAD (where it stands now)."""
    from kigit_gui import kigit

    hardware = await kigit.example(tmp_path / "ex")
    await open_at(user, monkeypatch, str(hardware))
    await user.should_see("Pick two commits on the left", retries=100)
    rows = {r["subject"].split(":")[0].split(",")[0]: r for r in commit_table(user).rows}
    opened_on = rows["Rework the power"]["hash"]
    done_at = rows["Rename VIN to VBUS"]["hash"]
    head = commit_table(user).rows[1]["hash"]
    asked = []
    monkeypatch.setattr(ui, "run_javascript", lambda code, **kw: asked.append(code))

    user.find(marker="discussions-button").click()
    await user.should_see(marker="discussion-row")
    user.find(marker="discussion-7e3a90c4").click()  # TP1's, in the example
    await user.should_see("TP1 is in the way of the rail")
    links = [e for e in user.client.elements.values() if "discussion-commit" in e._markers]  # noqa: SLF001
    # The header's (opened on), then one per message: Author B's (opened on), Author A's (done at).
    assert [e.text for e in links] == [opened_on[:7], opened_on[:7], done_at[:7]]

    # Done at d627454: compared with where it was opened, TP1 shown (gone by then: removed).
    user.find(marker="discussion-commit", content=done_at[:7]).click()
    viewer = marked(user, "viewer")
    for _ in range(100):
        if "/diffs/" in (viewer.props.get("src") or ""):
            break
        await asyncio.sleep(0.1)
    await user.should_see(f"{opened_on[:7]} ↔ {done_at[:7]}", retries=50)
    assert any('"name": "TP1"' in c and "postMessage" in c for c in asked)  # shown once it's loaded

    # The opening commit's own link: where it stands now, at HEAD.
    asked.clear()
    user.find(marker="discussions-button").click()
    user.find(marker="discussion-7e3a90c4").click()
    await user.should_see("TP1 is in the way of the rail")
    links = [e for e in user.client.elements.values() if "discussion-commit" in e._markers]  # noqa: SLF001
    with user.client:  # links[0], the header's (two links have that text)
        from nicegui.events import GenericEventArguments, handle_event
        for listener in list(links[0]._event_listeners.values()):  # noqa: SLF001
            handle_event(listener.handler, GenericEventArguments(sender=links[0], client=user.client, args=None))
    await user.should_see(f"{opened_on[:7]} ↔ {head[:7]}", retries=50)
    assert any('"name": "TP1"' in c for c in asked)


async def test_discussion_stays_open_and_messages_can_be_edited(user: User, monkeypatch, tmp_path: Path) -> None:
    """Opened from the review panel, the chat stays open after Send (the panel
    redraws its list then); your own messages can be edited, others' can't."""
    from kigit_gui import threads

    project = make_fixture_repo(tmp_path / "repo")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    v2 = next(r for r in commit_table(user).rows if r["subject"].startswith("v2"))
    await select(user, [v2])
    user.find(marker="review-button").click()
    await user.should_see(marker="review-request", retries=100)
    user.find(marker="review-request").click()
    await user.should_see(marker="request-title")
    user.find(marker="request-title").type("C1 placement")
    user.find(marker="request-body").type("Too clsoe to U1.")
    user.find(marker="request-go").click()
    await user.should_see(marker="review-discussion")
    t = threads.all_threads(project)[0]
    threads.add(project, t.id, "Someone else", "", "Why?")  # a colleague's reply, pulled

    user.find(marker="review-discussion").click()  # from the review panel
    await user.should_see(marker="discussion-title")
    user.find(marker="discussion-reply").type("Moving it.")
    user.find(marker="discussion-send").click()
    await user.should_see("Moving it.")
    dialog = marked(user, "discussion-title")
    while not isinstance(dialog, ui.dialog):
        dialog = dialog.parent_slot.parent
    assert dialog.value and not dialog.is_deleted  # still open
    assert marked(user, "discussion-reply").value == ""  # sent, so emptied

    # Edit: a pencil on your own messages only (two of three here).
    assert len([e for e in user.client.elements.values() if "discussion-edit" in e._markers]) == 2  # noqa: SLF001
    first = next(e for e in user.client.elements.values() if "discussion-edit" in e._markers)  # noqa: SLF001
    from nicegui.events import GenericEventArguments, handle_event
    with user.client:
        for listener in list(first._event_listeners.values()):  # noqa: SLF001
            handle_event(listener.handler, GenericEventArguments(sender=first, client=user.client, args=None))
    await user.should_see(marker="discussion-edit-box")
    box = marked(user, "discussion-edit-box")
    assert box.value == "Too clsoe to U1."
    with user.client:
        box.value = "Too close to U1."
    user.find(marker="discussion-edit-save").click()
    await user.should_see(marker="discussion-edited")
    m = threads.all_threads(project)[0].messages
    assert m[0].text == "Too close to U1." and m[0].edited and m[1].text == "Why?" and not m[1].edited
    assert dialog.value  # still open


async def test_discussion_links_and_deleting(user: User, monkeypatch, tmp_path: Path) -> None:
    """Copy a discussion's link; clicking one opens it; a link to one that's
    gone warns (pop-up, log, bell), also when a review with it is opened.
    Your own comments can be deleted."""
    from kigit_gui import notices, threads

    project = make_fixture_repo(tmp_path / "repo")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    t = threads.start(project, "C1 placement", "Too close.", "a" * 40, "kigit tests", "a" * 40)
    gone = threads.start(project, "Old point", "x", "a" * 40, "kigit tests", "a" * 40)
    copied = []
    monkeypatch.setattr(ui.clipboard, "write", lambda text: copied.append(text))

    emit(user, "kigit_open_thread", t.id)  # a link clicked in a note or message
    await user.should_see(marker="discussion-title")
    user.find(marker="discussion-copy-link").click()
    assert copied == [f"[C1 placement](threads/{t.id}.md)"]
    await user.should_see("Link copied")

    threads.path_of(project, gone).unlink()  # deleted (or not pulled)
    before = len(notices.items)
    emit(user, "kigit_open_thread", gone.id)
    await user.should_see(f"That discussion ({gone.id}) is gone")
    assert notices.items[0].level == "warning" and gone.id in notices.items[0].title and len(notices.items) == before + 1

    # A review that links to it: warned once when it's opened.
    v2 = next(r for r in commit_table(user).rows if r["subject"].startswith("v2"))
    from kigit_gui import review as review_mod
    review_mod.save(project, review_mod.Review(commit=v2["hash"], parent=v2["parent"], subject=v2["subject"],
                                               summary=f"See {copied[0]} and [old](threads/{gone.id}.md)."))
    await select(user, [v2])
    user.find(marker="review-button").click()
    await user.should_see(f"links to a discussion that's gone ({gone.id})", retries=100)
    review_warnings = lambda: [n for n in notices.items if "links to a discussion that's gone" in n.title  # noqa: E731
                               and gone.id in n.title]
    assert len(review_warnings()) == 1 and t.id not in review_warnings()[0].title  # only the one that's gone
    user.find(marker="review-button").click()  # opened again: not warned again
    await asyncio.sleep(0.5)
    assert len(review_warnings()) == 1

    # Delete your own comment, after a confirmation.
    emit(user, "kigit_open_thread", t.id)
    await user.should_see(marker="discussion-delete")
    user.find(marker="discussion-delete").click()
    await user.should_see(marker="discussion-delete-confirm")
    user.find(marker="discussion-delete-confirm").click()
    for _ in range(30):
        if not threads.all_threads(project)[0].messages:
            break
        await asyncio.sleep(0.1)
    assert next(x for x in threads.all_threads(project) if x.id == t.id).messages == []


async def test_copy_review_links_from_the_commit_list(user: User, monkeypatch, tmp_path: Path) -> None:
    """Right-click a commit: copy its review's link or file path, or its
    hash. A review link opens that review; one that's gone warns. Discussion
    rows in the review panel have their own copy button."""
    from kigit_gui import notices, review as review_mod, threads

    project = make_fixture_repo(tmp_path / "repo")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    copied = []
    monkeypatch.setattr(ui.clipboard, "write", lambda text: copied.append(text))
    rows = commit_table(user).rows
    v2 = next(r for r in rows if r["subject"].startswith("v2"))
    other = next(r for r in rows if r["subject"] == "docs only")
    path = review_mod.save(project, review_mod.Review(commit=v2["hash"], parent=v2["parent"], subject=v2["subject"],
                                                      summary="x"))
    user.find(marker="open-button").click()  # reload: v2 is now reviewed
    for _ in range(100):
        v2 = next((r for r in commit_table(user).rows if r["hash"] == v2["hash"]), v2)
        if v2["reviewed"]:
            break
        await asyncio.sleep(0.1)
    assert v2["reviewed"]

    table = commit_table(user)

    def right_click(row: dict) -> None:
        from nicegui.events import GenericEventArguments, handle_event
        with user.client:
            for listener in list(table._event_listeners.values()):  # noqa: SLF001
                if listener.type == "rowContextmenu":
                    handle_event(listener.handler, GenericEventArguments(sender=table, client=user.client,
                                                                         args=[{}, row, 0]))

    right_click(other)  # no review: only the hash
    assert not marked(user, "menu-review-link").enabled and marked(user, "menu-hash").enabled
    right_click(v2)
    assert marked(user, "menu-review-link").enabled and marked(user, "menu-review-path").enabled
    for item in ("menu-review-link", "menu-review-path", "menu-hash"):
        user.find(marker=item).click()
    assert copied == [f"[{v2['subject']}]({path.name})", str(path), v2["hash"]]

    emit(user, "kigit_open_review", path.stem)  # the link, clicked in a note
    await user.should_see(f"ID {path.stem}", retries=100)
    assert marked(user, "review-panel").value and marked(user, "review-id").text == f"ID {path.stem}"
    emit(user, "kigit_open_review", "deadbeef")
    await user.should_see("That review (deadbeef) is gone")
    assert "deadbeef" in notices.items[0].title

    t = threads.start(project, "C1 placement", "x", v2["hash"], "kigit tests", v2["hash"])
    user.find(marker="review-button").click()  # the panel lists it now
    await user.should_see(marker="review-discussion-link", retries=100)
    user.find(marker="review-discussion-link").click()
    assert copied[-1] == f"[C1 placement](threads/{t.id}.md)"
    assert not [e for e in user.client.elements.values() if "discussion-title" in e._markers]  # not opened  # noqa: SLF001


async def test_change_what_a_note_or_discussion_points_at(user: User, monkeypatch, tmp_path: Path) -> None:
    """A note or a discussion pointed at the wrong thing can be pointed at
    what's pinned now; only the discussion's opener can change it."""
    from kigit_gui import review as review_mod, threads

    project = make_fixture_repo(tmp_path / "repo")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    v2 = next(r for r in commit_table(user).rows if r["subject"].startswith("v2"))
    await select(user, [v2])
    user.find(marker="review-button").click()
    await user.should_see(marker="review-add-note", retries=100)
    seen = {"old": v2["parent"], "new": v2["hash"], "side": "new"}
    emit(user, "kigit_pinned", {"tab": "pcb", "kind": "footprint", "name": "R2", "seen": seen})  # the wrong one
    user.find(marker="review-add-note").click()
    await user.should_see("Footprint R2")
    emit(user, "kigit_pinned", {"tab": "pcb", "kind": "footprint", "name": "C1", "seen": seen})
    user.find(marker="review-note-repoint-pinned").click()  # instead: C1
    await user.should_see("Unsaved changes")
    emit(user, "kigit_pinned", {"tab": "sch", "kind": "part", "name": "R2", "seen": seen})
    user.find(marker="review-note-repoint-add").click()  # as well: C1, R2
    emit(user, "kigit_pinned", {"tab": "pcb", "kind": "net", "name": "GND", "seen": seen})
    user.find(marker="review-note-repoint-add").click()  # C1, R2, GND
    chips = [e for e in user.client.elements.values() if "review-note-anchor" in e._markers]  # noqa: SLF001
    assert [c.text for c in chips] == ["Footprint C1", "Part R2", "PCB net GND"]
    from nicegui.events import GenericEventArguments, handle_event
    with user.client:  # the x on R2's chip
        for listener in list(chips[1]._event_listeners.values()):  # noqa: SLF001
            if listener.type == "remove":
                handle_event(listener.handler, GenericEventArguments(sender=chips[1], client=user.client, args=None))
    user.find(marker="review-write").click()
    for _ in range(30):
        written = review_mod.all_reviews(project).get(v2["hash"])
        if written:
            break
        await asyncio.sleep(0.1)
    assert [a.name for a in review_mod.load(written).notes[0].anchors] == ["C1", "GND"]  # was R2

    mine = threads.start(project, "Crystal", "x", v2["hash"], "kigit tests", v2["hash"],
                         review_anchor("R2", seen))
    theirs = threads.start(project, "Theirs", "x", v2["hash"], "Someone else", v2["hash"], review_anchor("R2", seen))
    emit(user, "kigit_open_thread", theirs.id)
    await user.should_see(marker="discussion-title")
    assert not [e for e in user.client.elements.values() if "discussion-repoint" in e._markers]  # noqa: SLF001
    emit(user, "kigit_open_thread", mine.id)
    await user.should_see(marker="discussion-repoint")
    user.find(marker="discussion-repoint-add").click()  # GND, still pinned: R2 and GND
    await user.should_see("Changed what it's about")
    t = next(x for x in threads.all_threads(project) if x.id == mine.id)
    assert [a.name for a in t.anchors] == ["R2", "GND"] and t.messages[-1].kind == "repointed"
    user.find(marker="discussion-repoint-pinned").click()  # GND instead
    for _ in range(30):
        t = next(x for x in threads.all_threads(project) if x.id == mine.id)
        if len(t.anchors) == 1:
            break
        await asyncio.sleep(0.1)
    assert [a.name for a in t.anchors] == ["GND"]


async def test_rename_a_discussion_and_retitle_a_note(user: User, monkeypatch, tmp_path: Path) -> None:
    """Whoever opened a discussion can rename it (the chat keeps the old
    title); a note's title is a text box when it's being edited."""
    from kigit_gui import threads

    project = make_fixture_repo(tmp_path / "repo")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    mine = threads.start(project, "Crystl", "x", "a" * 40, "kigit tests", "a" * 40)
    theirs = threads.start(project, "Theirs", "x", "a" * 40, "Someone else", "a" * 40)
    emit(user, "kigit_open_thread", theirs.id)
    await user.should_see(marker="discussion-title")
    assert not [e for e in user.client.elements.values() if "discussion-rename" in e._markers]  # noqa: SLF001
    emit(user, "kigit_open_thread", mine.id)
    await user.should_see(marker="discussion-rename")
    user.find(marker="discussion-rename").click()
    await user.should_see(marker="discussion-title-input")
    with user.client:
        marked(user, "discussion-title-input").value = "Crystal footprint"
    user.find(marker="discussion-title-save").click()
    await user.should_see("Crystal footprint")
    t = next(x for x in threads.all_threads(project) if x.id == mine.id)
    assert t.title == "Crystal footprint" and t.messages[-1].text == "Was: Crystl"

    v2 = next(r for r in commit_table(user).rows if r["subject"].startswith("v2"))
    await select(user, [v2])
    user.find(marker="review-button").click()
    await user.should_see(marker="review-add-note", retries=100)
    user.find(marker="review-add-note").click()
    user.find(marker="review-note-title").type("Wrong title")
    with user.client:
        marked(user, "review-note-title").value = "Right title"
    await user.should_see("Unsaved changes")


async def test_mentions_in_the_chat_and_the_bell(user: User, monkeypatch, tmp_path: Path) -> None:
    """A link to your discussion from another shows in your chat ("mentioned
    this in ...", which opens it); a new one, pulled, rings the bell (@)."""
    from kigit_gui import notices, threads

    project = make_fixture_repo(tmp_path / "repo")
    mine = threads.start(project, "C1 placement", "x", "a" * 40, "kigit tests", "a" * 40)
    threads.start(project, "Older", f"See {threads.link_markdown(mine)}", "a" * 40, "Someone else", "a" * 40)
    before = {n.id for n in notices.items}  # (the list is shared by the tests in a run)
    for n in notices.items:
        n.read = True  # earlier tests' warnings would show "!", which comes before "@"
    ours = lambda: [n for n in notices.items if n.level == "mention" and n.id not in before]  # noqa: E731
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    assert not ours()  # what was there already: no news
    other = threads.start(project, "USB-C recessed", f"Like {threads.link_markdown(mine)}", "a" * 40,
                          "Someone else", "a" * 40)  # as if pulled
    for _ in range(80):  # the folder is watched every 4 s
        if ours():
            break
        await asyncio.sleep(0.1)
    told = ours()
    assert len(told) == 1 and 'mentioned "C1 placement" in the discussion "USB-C recessed"' in told[0].title
    badge = marked(user, "notices-badge")
    for _ in range(30):
        if badge.visible:
            break
        await asyncio.sleep(0.1)
    assert badge.visible and badge.text == "@"

    emit(user, "kigit_open_thread", mine.id)
    await user.should_see("Someone else mentioned this in the discussion \"USB-C recessed\"")
    assert len([e for e in user.client.elements.values() if "discussion-mention" in e._markers]) == 2  # noqa: SLF001
    rows = [e for e in user.client.elements.values() if "discussion-mention" in e._markers]  # noqa: SLF001
    row = next(r for r in rows if any("USB-C" in str(getattr(c, "text", "")) for c in r.descendants()))
    from nicegui.events import GenericEventArguments, handle_event
    with user.client:  # click it: that discussion opens
        for listener in list(row._event_listeners.values()):  # noqa: SLF001
            handle_event(listener.handler, GenericEventArguments(sender=row, client=user.client, args=None))
    for _ in range(30):
        titles = [e.text for e in user.client.elements.values() if "discussion-title" in e._markers]  # noqa: SLF001
        if "USB-C recessed" in titles:
            break
        await asyncio.sleep(0.1)
    assert "USB-C recessed" in titles and other.id


async def test_activity_heatmap(user: User, monkeypatch, tmp_path: Path) -> None:
    """What you do is counted per day in the project (a comparison here) and
    shown as a year's heatmap behind the header's button."""
    from kigit_gui import activity

    project = make_fixture_repo(tmp_path / "repo")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    await select(user, [rows[1], rows[2]])
    user.find(marker="compare-button").click()
    for _ in range(100):
        if activity.load():
            break
        await asyncio.sleep(0.1)
    assert list(activity.load().values()) == [{"compare": 1}]
    assert activity.path().is_relative_to(project / "reviews" / "activity")  # in the project, for git
    user.find(marker="activity-button").click()
    await user.should_see("1 in the last year")
    await user.should_see("1 comparison")
    assert "1 on " in marked(user, "activity-heatmap").content


async def test_notebook(user: User, monkeypatch, tmp_path: Path) -> None:
    """Your notes in reviews/: the ones about what's pinned (counted on the
    header button), pins, saving as you type, N for a quick note, the log."""
    from kigit_gui import notebook

    project = make_fixture_repo(tmp_path / "repo")
    vault = project / "reviews" / "Notes" / "Power"
    vault.mkdir(parents=True)
    (vault / "Decoupling.md").write_text("# Decoupling\n\nC1 sits next to U1.\n", encoding="utf-8")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    seen = {"old": rows[2]["hash"], "new": rows[1]["hash"], "side": "new"}
    emit(user, "kigit_pinned", {"tab": "pcb", "kind": "footprint", "name": "C1", "seen": seen})
    badge = marked(user, "notebook-badge")
    assert badge.visible and badge.text == "1"  # Decoupling.md mentions C1

    user.find(marker="notebook-button").click()
    await user.should_see(marker="notebook-about-note")
    user.find(marker="notebook-about-note").click()  # open it
    await user.should_see(marker="notebook-text")
    user.find(marker="notebook-pin").click()  # pin C1 to it
    assert [a.name for a in notebook.read(vault / "Decoupling.md").pins] == ["C1"]
    with user.client:
        marked(user, "notebook-text").value = "# Decoupling\n\nC1 sits next to U1. 100n is enough."
    for _ in range(30):  # saved by itself, shortly after typing stops
        if "100n" in (vault / "Decoupling.md").read_text(encoding="utf-8"):
            break
        await asyncio.sleep(0.1)
    assert "100n is enough" in (vault / "Decoupling.md").read_text(encoding="utf-8")
    assert (vault / "Decoupling.md").read_text(encoding="utf-8").startswith("# Decoupling\n")

    emit(user, "kigit_quick_note", None)  # N
    await user.should_see("About C1")
    quick = vault / "About C1.md"  # in the folder of the note you were in
    assert quick.exists() and [a.name for a in notebook.read(quick).pins] == ["C1"]

    user.find(marker="notebook-log").click()
    await user.should_see(marker="notebook-log-line")
    user.find(marker="notebook-log-line").type("Checked the decoupling")
    user.find(marker="notebook-log-add").click()
    for _ in range(30):
        if (vault / "Logs.md").exists():
            break
        await asyncio.sleep(0.1)
    text = (vault / "Logs.md").read_text(encoding="utf-8")
    assert text.startswith("## ") and "Checked the decoupling (Footprint C1" in text


async def test_the_owl_and_its_door(user: User, monkeypatch) -> None:
    """The owl lives in the page (no server work): its door is in the header,
    it's off unless you opened it before (kigit.owl in the browser), and it
    never takes a click."""
    from kigit_gui import owl, shortcuts

    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    door = marked(user, "owl-door")  # in the header, by the kigit logo
    assert 'id="kigit-owl-door"' in door.content and 'title="hoo?"' in door.content
    assert door.parent_slot.parent is marked(user, "home").parent_slot.parent
    assert "startle()" in owl.PAGE  # shake it off
    assert 'localStorage.getItem("kigit.owl") === "1"' in owl.PAGE  # off unless turned on
    assert "pointer-events: none" in owl.PAGE.split("#kigit-owl {", 1)[1].split("}", 1)[0]
    assert "kigit-owl" not in str(shortcuts.GROUPS)  # a secret: not in the shortcuts list
    assert 'id="kigit-lightbox"' in user.client.body_html  # pictures in reviews open full size


async def test_notebook_browse_rename_delete(user: User, monkeypatch, tmp_path: Path) -> None:
    """The Notebook browses folders like a file browser (in, and back up);
    notes and folders can be renamed, and deleted after a warning."""
    from kigit_gui.notebook_panel import NotebookPanel

    project = make_fixture_repo(tmp_path / "repo")
    vault = project / "reviews" / "Owl" / "System"
    vault.mkdir(parents=True)
    (vault / "USB.md").write_text("# USB\n\nCH340.\n", encoding="utf-8")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    user.find(marker="notebook-button").click()
    await user.should_see(marker="notebook-folder")
    nb = NotebookPanel.current

    def names(marker: str) -> list[str]:
        return [next(c.text for c in e.descendants() if isinstance(c, ui.label))
                for e in user.client.elements.values() if marker in e._markers]  # noqa: SLF001

    assert names("notebook-folder") == ["Owl"]
    with user.client:
        nb.go(project / "reviews" / "Owl")  # what clicking a folder does
    await user.should_see("System")
    assert names("notebook-folder") == ["System"] and marked(user, "notebook-up").enabled
    with user.client:
        nb.go(vault)
    await user.should_see("USB")
    assert names("notebook-note") == ["USB"]
    user.find(marker="notebook-up").click()  # back up
    await user.should_see("System")
    assert names("notebook-folder") == ["System"]

    async def answer(title, value):
        return "Systems"
    monkeypatch.setattr(nb, "_ask_name", answer)
    with user.client:
        await nb.rename_dialog(vault)  # ⋮ > Rename
    systems = project / "reviews" / "Owl" / "Systems"
    assert (systems / "USB.md").exists() and not vault.exists()
    await user.should_see("Systems")

    with user.client:
        task = asyncio.create_task(nb.delete_dialog(systems))  # ⋮ > Delete
    await user.should_see("Everything in it goes: 1 note")
    await user.should_see(marker="notebook-delete-uncommitted")  # never committed: gone for good
    user.find(marker="notebook-delete-go").click()
    await task
    assert not systems.exists() and (project / "reviews" / "Owl").exists()


async def test_notebook_in_its_own_tab(user: User, monkeypatch, tmp_path: Path) -> None:
    """The Notebook opens in a tab of its own (/notebook/{key}): wide, and
    what's pinned in kigit's tab (told through the browser) comes with it."""
    from kigit_gui.notebook_panel import NotebookPanel
    from kigit_gui.review_panel import project_key

    project = make_fixture_repo(tmp_path / "repo")
    (project / "reviews" / "Notes").mkdir(parents=True)
    (project / "reviews" / "Notes" / "Decoupling.md").write_text("# Decoupling\n\nC1 next to U1.\n", encoding="utf-8")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    opened = []
    monkeypatch.setattr(ui.navigate, "to", lambda url, new_tab=False: opened.append((url, new_tab)))
    user.find(marker="notebook-button").click()
    await user.should_see(marker="notebook-tab")
    user.find(marker="notebook-tab").click()
    key = project_key(project)
    assert opened == [(f"/notebook/{key}", True)]

    await user.open(f"/notebook/{key}")
    await user.should_see("Notebook")
    await user.should_see(marker="notebook-folder")
    nb = NotebookPanel.current
    assert nb.standalone and nb.key == key
    # kigit's tab says C1 is pinned: the notes about it show here.
    emit(user, "kigit_nb_message", {"type": "pinned", "key": key,
                                    "anchor": {"tab": "pcb", "kind": "footprint", "name": "C1"}})
    await user.should_see(marker="notebook-about-note")
    emit(user, "kigit_nb_message", {"type": "pinned", "key": "another-project",
                                    "anchor": {"tab": "pcb", "kind": "footprint", "name": "R9"}})
    assert nb.remote_pinned.name == "C1"  # another project's: not ours


async def test_commit_links_in_notes(user: User, monkeypatch, tmp_path: Path) -> None:
    """A commit hash clicked in a note: kigit's tab compares it with its
    parent (the first commit: with the working tree); a Notebook in its own
    tab hands it to kigit's tab; a hash that isn't a commit just says so."""
    from kigit_gui.notebook_panel import NotebookPanel
    from kigit_gui.review_panel import project_key

    project = make_fixture_repo(tmp_path / "repo")
    head, first = git(project, "rev-parse", "HEAD"), git(project, "rev-list", "--max-parents=0", "HEAD")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    nb = NotebookPanel.current
    asked = []

    async def compare(old, new, anchor):
        asked.append((old, new, anchor))
    monkeypatch.setattr(nb, "compare_cb", compare)
    emit(user, "kigit_open_commit", head[:7])  # a click in a rendered note
    for _ in range(20):
        if asked:
            break
        await asyncio.sleep(0.05)
    assert asked == [(git(project, "rev-parse", "HEAD^"), head, None)]
    emit(user, "kigit_nb_message", {"type": "commit", "key": project_key(project), "hash": first})  # from a notes tab
    for _ in range(20):
        if len(asked) == 2:
            break
        await asyncio.sleep(0.05)
    assert asked[1] == (first, "LOCAL", None)
    emit(user, "kigit_open_commit", "deadbee")
    await user.should_see("isn't a commit in this repository")
    assert len(asked) == 2

    # In a tab of its own: kigit's tab is asked to show it.
    await user.open(f"/notebook/{project_key(project)}")
    await user.should_see("Notebook")
    tab = NotebookPanel.current
    posted = []
    monkeypatch.setattr(tab, "_post", lambda m: posted.append(m))
    emit(user, "kigit_open_commit", head[:7])
    assert posted == [{"type": "commit", "key": project_key(project), "hash": head}]
    await user.should_see(f"Showing {head[:7]} in kigit's tab")


async def test_bom_notes_page(user: User, monkeypatch, tmp_path: Path) -> None:
    """The BOM page's notes (/bom-notes/{key}?bom=job&pane=1): the line picked
    there, a new note about it (pinned to its parts), + Notes opening its
    note, Pin this line, a commit added, and another job's lines ignored."""
    from kigit_gui import notebook
    from kigit_gui.notebook_panel import NotebookPanel
    from kigit_gui.review_panel import project_key

    project = make_fixture_repo(tmp_path / "repo")
    key = project_key(project)
    await user.open(f"/bom-notes/{key}?bom=JOB1&pane=1")
    await user.should_see("BOM notes")
    nb = NotebookPanel.current
    assert nb.bom == "JOB1" and nb.compact and nb.standalone
    await user.should_see("Press + Notes on a BOM line")
    line = {"key": "1k|R_0603", "refs": ["R1", "R3"], "value": "1k", "mpn": "RC0603FR-071KL",
            "manufacturer": "YAGEO", "footprint": "R_0603"}
    emit(user, "kigit_bom_message", {"type": "line", "job": "OTHER", "line": {**line, "refs": ["R9"]}})
    assert nb.bom_line is None  # another BOM page's
    emit(user, "kigit_bom_message", {"type": "line", "job": "JOB1", "line": line, "open": True})
    await user.should_see("no notes yet")
    user.find(marker="bom-notes-new").click()
    await user.should_see(marker="notebook-text")
    made = project / "reviews" / notebook.BOM / "1k (R1, R3).md"
    assert made.exists()
    note = notebook.read(made)
    assert [a.name for a in note.pins] == ["R1", "R3"]
    assert note.pins[0].seen.old == git(project, "rev-parse", "HEAD")
    assert "- **Chosen at:** [`" in note.text and "](#commit=" in note.text

    # Another line with an extra part: Pin this line adds only what's new.
    emit(user, "kigit_bom_message", {"type": "line", "job": "JOB1", "line": {**line, "refs": ["R1", "R3", "R5"]}})
    await user.should_see(marker="bom-notes-pin-line")
    user.find(marker="bom-notes-pin-line").click()
    assert [a.name for a in notebook.read(made).pins] == ["R1", "R3", "R5"]

    # A commit, picked from the history, goes at the end of the note.
    user.find(marker="bom-notes-commit").click()
    await user.should_see(marker="bom-notes-commit-row", retries=50)
    from nicegui.testing.user_interaction import UserInteraction
    first = next(iter(user.find(marker="bom-notes-commit-row").elements))
    UserInteraction(user, {first}, None).click()
    for _ in range(30):
        if "- Commit [`" in made.read_text(encoding="utf-8"):
            break
        await asyncio.sleep(0.1)
    assert "- Commit [`" in made.read_text(encoding="utf-8")

    # + Notes on a line that has a note: that note opens.
    nb.note = None
    emit(user, "kigit_bom_message", {"type": "line", "job": "JOB1", "line": {**line, "refs": ["R5"]}, "open": True})
    assert nb.note is not None and nb.note.path == made


def review_anchor(name: str, seen: dict):
    from kigit_gui.review import Anchor
    return Anchor.from_dict({"tab": "pcb", "kind": "footprint", "name": name, "seen": seen})


async def test_pulled_discussions_show_up(user: User, monkeypatch, tmp_path: Path) -> None:
    """A discussion that arrives on disk (a git pull) is picked up by itself."""
    from kigit_gui import threads

    project = make_fixture_repo(tmp_path / "repo")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    head = git(project, "rev-parse", "HEAD")
    threads.start(project, "From a colleague", "Please check the GND pour.", head, "Author B", head)
    badge = marked(user, "discussions-badge")
    for _ in range(80):  # checked every 4 s
        if badge.visible:
            break
        await asyncio.sleep(0.1)
    assert badge.visible and badge.text == "1"


async def test_why_a_commit_cant_be_reviewed(user: User, monkeypatch) -> None:
    """Review is off for the first commit and the working tree, and the line
    next to it says why."""
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    first = next(r for r in rows if r["subject"] == "v1: first board")
    await select(user, [first])
    assert not marked(user, "review-button").enabled
    await user.should_see("the first commit has nothing before it to review against")
    await select(user, [rows[0]])  # the working tree
    assert not marked(user, "review-button").enabled
    await user.should_see("your uncommitted changes can't be reviewed until you commit them")
    assert "It can't be reviewed" in rows[0]["tip"]
    await select(user, [rows[1]])  # a commit: fine
    assert marked(user, "review-button").enabled
    await user.should_see("review it, or pick one more")


async def test_panels_are_resizable(user: User, monkeypatch) -> None:
    """Both side panels have a drag handle; a drag's end sets the drawer's width."""
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    for key in ("commits", "review"):
        grip = user.find(marker=f"grip-{key}").elements.pop()
        drawer = user.client.elements[int(grip.props["data-drawer"])]
        assert drawer.props["width"] == 480
        emit(user, "kigit_panel_width", {"id": drawer.id, "width": 700})
        assert drawer.props["width"] == 700
        emit(user, "kigit_panel_width", {"id": drawer.id, "width": "wide"})  # ignored
        assert drawer.props["width"] == 700


async def test_panels_hide_to_a_rail(user: User, monkeypatch, tmp_path: Path) -> None:
    """The commit list and the review panel hide to a rail on their edge (a
    mini drawer), come back from it, remember it, and open in a new tab."""
    project = make_fixture_repo(tmp_path / "repo")
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    opened = []
    monkeypatch.setattr(ui.navigate, "to", lambda url, new_tab=False: opened.append((url, new_tab)))
    commits = marked(user, "grip-commits").parent_slot.parent
    assert not commits.props.get("mini")
    user.find(marker="commits-hide").click()
    assert commits.props.get("mini") is True
    assert "q-mini-drawer-only" in marked(user, "commits-rail").classes  # what shows while hidden
    assert "q-mini-drawer-hide" in marked(user, "commits-hide").parent_slot.parent.parent_slot.parent.classes
    user.find(marker="commits-rail").click()
    assert not commits.props.get("mini")
    emit(user, "kigit_panel_hidden", {"key": "commits", "hidden": True})  # remembered from last time
    assert commits.props.get("mini") is True
    emit(user, "kigit_panel_hidden", {"key": "nope", "hidden": True})  # ignored
    user.find(marker="commits-rail").click()

    # The commit list's new tab: this project in another kigit tab.
    user.find(marker="commits-newtab").click()
    assert opened and opened[-1][1] is True and opened[-1][0].startswith("/?folder=")
    import urllib.parse
    q = urllib.parse.parse_qs(opened[-1][0][2:])
    assert Path(q["folder"][0]) == project and q["board"][0].endswith(".kicad_pcb")

    # The review panel: hide, rail, and back when a review is asked for again.
    rows = commit_table(user).rows
    v2 = next(r for r in rows if r["subject"].startswith("v2"))
    await select(user, [v2])
    user.find(marker="review-button").click()
    await user.should_see(marker="review-hide", retries=100)
    drawer = marked(user, "review-panel")
    user.find(marker="review-hide").click()
    assert drawer.props.get("mini") is True and drawer.value
    marked(user, "review-rail")  # exists, shown by Quasar while mini
    user.find(marker="review-rail").click()
    assert not drawer.props.get("mini")

    # Not written yet: no page to open; written: the Reviews page at it.
    user.find(marker="review-newtab").click()
    await user.should_see("isn't written yet")
    user.find(marker="review-summary").type("Looks fine.")
    user.find(marker="review-write").click()
    await user.should_see("Written", retries=50)
    user.find(marker="review-newtab").click()
    url = opened[-1][0]
    assert url.startswith("/reviews-doc/") and "/reviews/" in url  # the review's own page

    user.find(marker="review-hide").click()
    user.find(marker="review-button").click()  # asking for it shows it again
    for _ in range(50):
        if not drawer.props.get("mini"):
            break
        await asyncio.sleep(0.1)
    assert not drawer.props.get("mini")


async def test_reviews_page_button(user: User, monkeypatch) -> None:
    """The Reviews button opens the project's reviews page in a new tab."""
    from kigit_gui import review_doc

    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    # Catch the new tab instead of following it (the test app has no page routes).
    opened = []
    monkeypatch.setattr(ui.navigate, "to", lambda url, new_tab=False: opened.append((url, new_tab)))
    user.find(marker="reviews-doc").click()
    for _ in range(20):
        if opened:
            break
        await asyncio.sleep(0.05)
    assert len(opened) == 1 and opened[0][1] is True
    url = opened[0][0]
    assert url.startswith("/reviews-doc/")
    page = await review_doc._doc(url.rsplit("/", 1)[1])  # noqa: SLF001
    assert page.status_code == 200 and b"Home</a>" in page.body and b">Reviews</a>" in page.body  # the home page


async def test_wrap_messages(user: User, monkeypatch) -> None:
    """The switch wraps long commit messages instead of cutting them off."""
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    table = commit_table(user)
    assert "kigit-wrap" not in table.classes
    user.find(marker="wrap-messages").click()
    assert "kigit-wrap" in table.classes
    assert [c["name"] for c in table.columns] == ["graph", "short", "tags", "subject"]  # date under the hash
    user.find(marker="wrap-messages").click()
    assert "kigit-wrap" not in table.classes
    assert [c["name"] for c in table.columns] == ["graph", "short", "tags", "date", "subject"]


async def _new_bom_job(user: User):
    from kigit_gui import bom

    before = set(bom.jobs)
    user.find(marker="bom-button").click()
    for _ in range(100):
        made = [bom.jobs[k] for k in set(bom.jobs) - before]
        if made:
            return made[0]
        await asyncio.sleep(0.1)
    raise AssertionError("no BOM job was made")


async def test_project_without_git_has_a_bom(user: User, monkeypatch, tmp_path: Path) -> None:
    """A project outside git: no commits, but BOM reads it from disk (2D
    board included), and Compare folders starts with it as the new copy."""
    copy = tmp_path / "copy"
    shutil.copytree(REPO_ROOT / "tests" / "fixtures" / "v2", copy)
    await open_at(user, monkeypatch, str(copy))
    await user.should_see("isn't in a git repository", retries=50)
    job = await _new_bom_job(user)
    assert Path(job.board) == copy / "demo.kicad_pcb" and "on disk (no git)" in job.title
    assert job.rev == app.LOCAL and job.data["summary"]["parts"] > 0
    board = json.loads((app.CACHE / job.board_json).read_text(encoding="utf-8"))
    assert any(it["k"] == "p" and it.get("ref") for it in board["items"])
    user.find(marker="compare-folders").click()
    await user.should_see(marker="folder-new", retries=50)
    assert Path(marked(user, "folder-new").value) == copy


def _owl_copy(name: str, dest: Path) -> Path:
    """The KiCad files of one of the real OwlKit copies (tests/test_examples/
    non_git_files), copied outside any git repo."""
    dest.mkdir(parents=True)
    for f in (REPO_ROOT / "tests" / "test_examples" / "non_git_files" / name).iterdir():
        if f.is_file() and f.suffix.startswith(".kicad_"):
            shutil.copy2(f, dest / f.name)
    return dest


async def test_bom_follows_the_folders_compared(user: User, monkeypatch, tmp_path: Path) -> None:
    """With a git project open, comparing two folders (two real copies of a
    board) makes BOM show the newer folder's board, not the git project's."""
    old = _owl_copy("OwlKit-38fc8742", tmp_path / "old")
    new = _owl_copy("OwlKit-805531ee", tmp_path / "new")
    await open_at(user, monkeypatch, PROJECT)
    await user.should_see("Pick two commits on the left", retries=50)
    user.find(marker="compare-folders").click()
    await user.should_see(marker="folder-old", retries=50)
    for key, folder in (("old", old), ("new", new)):
        box = marked(user, f"folder-{key}")
        box.value = str(folder)
        user.find(marker=f"folder-{key}").trigger("keydown.enter")
    for _ in range(100):
        if marked(user, "compare-folders-go").enabled:
            break
        await asyncio.sleep(0.1)
    user.find(marker="compare-folders-go").click()
    await user.should_see("(no git)", retries=100)
    # The git project open before is left: no commits, no discussions badge.
    assert commit_table(user).rows == []
    assert not marked(user, "discussions-badge").visible
    await user.should_see("old ↔ new")
    job = await _new_bom_job(user)
    assert Path(job.board) == new / "owl_v1.kicad_pcb" and "on disk (no git)" in job.title
    assert job.data["summary"]["parts"] == 69  # the newer copy's (it has C20, C21, D5, ...)
    assert any("C20" in line["refs"] for line in job.data["lines"])
    board = json.loads((app.CACHE / job.board_json).read_text(encoding="utf-8"))  # its 2D board, from disk
    assert any(it.get("ref") == "C20" for it in board["items"])
