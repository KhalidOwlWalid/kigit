"""The board picker belongs to the comparison on screen."""

import asyncio
import shutil
from pathlib import Path

import pytest
from nicegui.events import GenericEventArguments, handle_event
from nicegui.testing import User

from fixture_repo import FIXTURES, make_fixture_repo
from kigit_gui import app, board3d_diff, kigit, notices, sessions
from test_app import commit_table, emit, git, marked, open_at, select

pytestmark = pytest.mark.module_under_test(app)

OPEN = "board/demo.kicad_pcb"
RUN = "study/run1/room.kicad_pcb"
SAME = "a/reference.kicad_pcb"
ADDED = "study/run2/room.kicad_pcb"
REMOVED = "study/run0/room.kicad_pcb"


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "path", lambda: tmp_path / "sessions.json")
    repo = tmp_path / "repo"
    folder = make_fixture_repo(repo)

    def copy(path, version):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FIXTURES / version / "demo.kicad_pcb", repo / path)

    for path in (RUN, SAME, REMOVED):
        copy(path, "v1")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "Start the study")
    copy(RUN, "v2")
    copy(ADDED, "v2")
    (repo / REMOVED).unlink()
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "Revise the study")
    return folder


async def compare(user, monkeypatch, project):
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    new, old = commit_table(user).rows[1:3]
    await select(user, [new, old])
    user.find(marker="compare-button").click()
    await user.should_see(marker="viewer", retries=100)
    return old["hash"], new["hash"]


async def new_page(user, previous):
    for _ in range(100):
        src = marked(user, "viewer").props.get("src")
        if src and src != previous:
            return src
        await asyncio.sleep(0.05)
    pytest.fail("No new comparison")


async def pick(user, side, path):
    before = marked(user, "viewer").props["src"]
    with user.client:
        marked(user, side + "-board").value = path
    return await new_page(user, before)


async def test_pick_and_reset(user: User, monkeypatch, project):
    pairs = []
    real = kigit.diff_html

    async def record(board, a, b, *args, **kwargs):
        pairs.append((a, b))
        return await real(board, a, b, *args, **kwargs)

    monkeypatch.setattr(kigit, "diff_html", record)
    old, new = await compare(user, monkeypatch, project)
    await user.should_see("demo.kicad_pcb is identical in both commits. 3 other boards changed: pick one above.")
    before = marked(user, "viewer").props["src"]
    for side, paths in (("old", [OPEN, REMOVED, RUN, SAME]), ("new", [OPEN, RUN, ADDED, SAME])):
        choice = marked(user, side + "-board")
        assert list(choice.options) == paths and choice.value == OPEN and choice.props["use-input"]
    assert marked(user, "new-board").options[ADDED] == f"{ADDED} · added"
    assert marked(user, "old-board").options[REMOVED] == f"{REMOVED} · removed"
    assert marked(user, "review-panel").value
    user.find(marker="review-summary").type("Save this thought")
    await pick(user, "new", RUN)
    assert pairs == [(old, new), (old, f"{new}:{RUN}")]
    assert marked(user, "old-board").value == OPEN
    assert not marked(user, "review-panel").value
    await user.should_not_see("identical in both commits")
    emit(user, "kigit_pinned", {"tab": "pcb", "kind": "footprint", "name": "C1"})
    await pick(user, "old", RUN)
    assert pairs[-1] == (f"{old}:{RUN}", f"{new}:{RUN}")
    await user.should_not_see("identical in both commits")
    await pick(user, "old", SAME)
    last = await pick(user, "new", SAME)
    await user.should_see("reference.kicad_pcb is identical in both commits.")
    user.find(marker="reset-board").click()
    reset = await new_page(user, last)
    assert reset.split("?")[0] == before.split("?")[0]  # cached
    assert len(pairs) == 5 and sessions.load()[0].last.new == new
    assert marked(user, "old-board").value == marked(user, "new-board").value == OPEN
    await user.should_see("Save this thought")
    assert marked(user, "review-panel").value


async def test_resume_and_3d(user: User, monkeypatch, project):
    old, new = await compare(user, monkeypatch, project)
    src = await pick(user, "old", RUN)
    last = sessions.load()[0].last
    assert (last.old, last.new) == (f"{old}:{RUN}", new)
    assert last.old_label == f"{old[:7]} · run1/room"
    user.find(marker="home").click()
    assert not marked(user, "board-bar").visible
    user.find(marker="session-resume").click()
    assert (await new_page(user, src)).split("?")[0] == src.split("?")[0]
    assert marked(user, "old-board").value == RUN
    assert not marked(user, "review-panel").value

    made = []

    async def model(board, rev, out):
        made.append(rev)
        out.write_bytes(b"glTF")
        return kigit.Made3d([], [])

    monkeypatch.setattr(kigit, "board3d", model)
    with user.client:
        marked(user, "dock-side").value = "both"
    user.find(marker="dock-button").click()
    dock = marked(user, "dock-viewer")
    for _ in range(100):
        if "/board3d-grid" in dock.props.get("src", ""):
            break
        await asyncio.sleep(0.05)
    assert "run1%2Froom" in dock.props["src"] and "Start+the+study" in dock.props["src"]
    before = set(board3d_diff.jobs)
    user.find(marker="diff3d-button").click()
    for _ in range(100):
        jobs = [v for k, v in board3d_diff.jobs.items() if k not in before]
        if jobs and (jobs[0].done or jobs[0].error):
            break
        await asyncio.sleep(0.05)
    assert jobs[0].done and "run1/room" in jobs[0].title
    assert sorted(made) == sorted([last.old, new])  # reused by 3D diff


async def test_one_board(user: User, monkeypatch, tmp_path):
    project = make_fixture_repo(tmp_path / "repo")
    # Open the original path, so these comparisons don't span a rename.
    git(project.parent, "mv", "board", "hw")
    project = project.parent / "hw"
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    await select(user, rows[2:4])
    user.find(marker="compare-button").click()
    await user.should_see(marker="viewer", retries=100)
    assert not marked(user, "board-bar").visible
    await select(user, rows[3:5])
    user.find(marker="compare-button").click()
    await user.should_see("demo.kicad_pcb is identical in both commits.", retries=50)
    await user.should_not_see(marker="old-board")


async def test_local_path_is_read_again(user: User, monkeypatch, project):
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    await select(user, commit_table(user).rows[:2])
    user.find(marker="compare-button").click()
    await user.should_see(marker="new-board", retries=50)

    async def page():
        src = await pick(user, "new", RUN)
        assert sessions.load()[0].last.new == f"LOCAL:{RUN}"
        return (app.CACHE / src.split("/diffs/")[1].split("?")[0]).read_text(encoding="utf-8")

    before = await page()
    await pick(user, "new", OPEN)
    shutil.copyfile(FIXTURES / "v1/demo.kicad_pcb", project.parent / RUN)
    assert await page() != before
    assert marked(user, "new-board").options[RUN] == f"{RUN} · changed"


async def test_failed_pick_keeps_the_displayed_pair(user: User, monkeypatch, project):
    old, new = await compare(user, monkeypatch, project)
    src = marked(user, "viewer").props["src"]

    async def fail(*args, **kwargs):
        raise kigit.KigitError("Unreadable board")

    monkeypatch.setattr(kigit, "diff_html", fail)
    with user.client:
        marked(user, "new-board").value = RUN
    await user.should_see("Unreadable board", retries=50)
    assert marked(user, "viewer").props["src"] == src
    assert marked(user, "new-board").value == OPEN
    assert marked(user, "review-panel").value
    last = sessions.load()[0].last
    assert (last.old, last.new) == (old, new)


async def test_board_list_failure(user: User, monkeypatch, project):
    async def fail(*args):
        raise kigit.KigitError("Cannot read the trees")

    monkeypatch.setattr(kigit, "boards", fail)
    await compare(user, monkeypatch, project)
    assert not marked(user, "board-bar").visible and marked(user, "board-warning").visible
    await user.should_see("Couldn't list boards: Cannot read the trees")
    assert any(n.level == "warning" and "Cannot read the trees" in n.title for n in notices.items)


@pytest.mark.parametrize("slow", ["diff_html", "boards"])
async def test_superseded_comparison(user: User, monkeypatch, project, slow):
    entered, release = asyncio.Event(), asyncio.Event()
    real = getattr(kigit, slow)

    async def delay_first(*args, **kwargs):
        result = await real(*args, **kwargs)
        if not entered.is_set():
            entered.set()
            await release.wait()
        return result

    monkeypatch.setattr(kigit, slow, delay_first)
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    rows = commit_table(user).rows
    await select(user, rows[1:3])
    before = asyncio.all_tasks()
    user.find(marker="compare-button").click()
    comparison = asyncio.gather(*(asyncio.all_tasks() - before))
    await asyncio.wait_for(entered.wait(), 5)
    if slow == "boards":
        await select(user, [rows[2]])
        user.find(marker="review-button").click()
        await user.should_see(marker="viewer", retries=50)
        assert ADDED not in marked(user, "new-board").options
    else:
        user.find(marker="open-button").click()
        await user.should_see("Pick two commits on the left", retries=50)
    viewer = marked(user, "viewer")
    previous = viewer.props.get("src")
    release.set()
    await asyncio.wait_for(comparison, 5)
    if slow == "boards":
        assert ADDED not in marked(user, "new-board").options
    assert viewer.props.get("src") == previous
    assert marked(user, "board-bar").visible == (slow == "boards")


def test_model_cache(project):
    board = str(project / "demo.kicad_pcb")
    commit = "a" * 40
    name = app.board3d_name(board, f"{commit}:{RUN}")
    assert name == app.board3d_name(board, f"{commit}:{RUN}")
    assert name != app.board3d_name(board, f"{commit}:{ADDED}")
    local = app.board3d_name(board, f"LOCAL:{RUN}", str(project.parent))
    assert local == app.board3d_name(board, f"LOCAL:{RUN}", str(project.parent))
    (project.parent / RUN).write_text("changed", encoding="utf-8")
    assert local != app.board3d_name(board, f"LOCAL:{RUN}", str(project.parent))


async def test_late_local_page_cannot_overwrite_a_newer_edit(user: User, monkeypatch, project):
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    await select(user, commit_table(user).rows[:2])
    user.find(marker="compare-button").click()
    await user.should_see(marker="new-board", retries=50)
    before = marked(user, "viewer").props["src"]
    entered, release = asyncio.Event(), asyncio.Event()

    async def diff(board, old, new, out, **kwargs):
        if not entered.is_set():
            entered.set()
            await release.wait()
            text = "earlier edit"
        else:
            text = "latest edit"
        out.write_text(text, encoding="utf-8")
        return []

    monkeypatch.setattr(kigit, "diff_html", diff)
    tasks = asyncio.all_tasks()
    user.find(marker="reset-board").click()
    earlier = asyncio.gather(*(asyncio.all_tasks() - tasks))
    await asyncio.wait_for(entered.wait(), 5)
    user.find(marker="reset-board").click()
    src = await new_page(user, before)
    release.set()
    await asyncio.wait_for(earlier, 5)
    html = app.CACHE / src.split("/diffs/")[1].split("?")[0]
    assert html.read_text(encoding="utf-8") == "latest edit"


async def test_open_board_missing_from_one_side(user: User, monkeypatch, project):
    real_diff, real_boards = kigit.diff_html, kigit.boards

    async def diff(board, a, b, out, **kwargs):
        if not a.endswith(".kicad_pcb"):
            raise kigit.KigitError("No board like it")
        return await real_diff(board, a, b, out, **kwargs)

    async def boards(*args):
        return [kigit.BoardFile(f.path, False, True, "added") if f.path == OPEN else f
                for f in await real_boards(*args)]

    monkeypatch.setattr(kigit, "diff_html", diff)
    monkeypatch.setattr(kigit, "boards", boards)
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    await select(user, commit_table(user).rows[1:3])
    user.find(marker="compare-button").click()
    await user.should_see("Pick a board for each side above.", retries=50)
    assert marked(user, "board-warning").visible
    with user.client:
        marked(user, "old-board").value = RUN
    await new_page(user, None)
    assert marked(user, "old-board").value == RUN


async def test_anchor_not_shown_on_another_board(user: User, monkeypatch, project):
    """A pin on the open board's R1 mustn't light up another board's R1."""
    hooks, shown = {}, []

    class Panel(app.ReviewPanel):
        def __init__(self, **kwargs):
            hooks["review"] = kwargs["focus"]
            super().__init__(**kwargs)

    class Notes(app.NotebookPanel):
        def __init__(self, **kwargs):
            hooks["notes"] = kwargs["focus"]
            super().__init__(**kwargs)

    monkeypatch.setattr(app, "ReviewPanel", Panel)
    monkeypatch.setattr(app, "NotebookPanel", Notes)
    monkeypatch.setattr(app, "focus_script", lambda frame, anchor: shown.append(anchor) or "0")
    await compare(user, monkeypatch, project)
    anchor = app.review.Anchor("pcb", "footprint", "R1", None)
    with user.client:
        hooks["review"](anchor)
        assert hooks["notes"](anchor) and len(shown) == 2
    await pick(user, "new", RUN)
    with user.client:
        hooks["review"](anchor)
        assert not hooks["notes"](anchor) and len(shown) == 2
    await user.should_see("press Reset above the viewer first")


async def test_resume_keeps_the_order(user: User, monkeypatch, project):
    old, new = await compare(user, monkeypatch, project)
    board = sessions.load()[0].board
    sessions.compared(board, sessions.Compared(new, old, new[:7], old[:7], ""))  # typed newer first
    src = marked(user, "viewer").props["src"]
    user.find(marker="home").click()
    user.find(marker="session-resume").click()
    await new_page(user, src)
    last = sessions.load()[0].last
    assert (last.old, last.new) == (new, old)


async def test_nothing_to_compare_leaves_a_running_comparison(user: User, monkeypatch, project):
    entered, release = asyncio.Event(), asyncio.Event()
    real = kigit.diff_html

    async def slow(*args, **kwargs):
        entered.set()
        await release.wait()
        return await real(*args, **kwargs)

    async def base(board, default, commit):
        return commit

    monkeypatch.setattr(kigit, "diff_html", slow)
    monkeypatch.setattr(kigit, "merge_base", base)
    await open_at(user, monkeypatch, str(project))
    await user.should_see("Pick two commits on the left", retries=50)
    table = commit_table(user)
    await select(user, table.rows[1:3])
    user.find(marker="compare-button").click()
    await asyncio.wait_for(entered.wait(), 5)
    with user.client:
        for listener in list(table._event_listeners.values()):  # noqa: SLF001
            if listener.type == "rowContextmenu":
                handle_event(listener.handler, GenericEventArguments(sender=table, client=user.client,
                                                                     args=[{}, table.rows[1], 0]))
    user.find(marker="menu-merge-base").click()
    await user.should_see("is already in", retries=50)
    release.set()
    await user.should_see(marker="viewer", retries=100)


async def test_late_strays_of_a_closed_project(user: User, monkeypatch, project):
    entered, release, again = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def find(*args):
        if entered.is_set():
            again.set()
            return []
        entered.set()
        await release.wait()
        return [object()]

    monkeypatch.setattr(app.rewritten, "find", find)
    await open_at(user, monkeypatch, str(project))
    await asyncio.wait_for(entered.wait(), 10)
    user.find(marker="open-button").click()
    await asyncio.wait_for(again.wait(), 10)
    release.set()
    await asyncio.sleep(0.2)
    await user.should_not_see("1 review is of commits on no branch")
