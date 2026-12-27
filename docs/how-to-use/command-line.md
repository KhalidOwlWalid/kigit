# Command Line

## Choosing revisions

```sh
kigit                      # HEAD vs the working tree
kigit HEAD~3               # HEAD~3 vs the working tree
kigit c46da63..HEAD        # two commits
kigit v1.0 v1.1 board.kicad_pcb
kigit main:board.kicad_pcb lab:study/run1/board.kicad_pcb   # the exact boards
```

If you give the newer revision first, kigit swaps them so "added" always means "added in the newer revision".

In a repository with several boards, `REV:PATH` names the exact board file on that side (also `LOCAL:PATH` for the working tree). PATH is relative to the git root, with forward slashes and no `..` parts. It goes with two separate revisions or `--3d`, not `OLD..NEW`.

## Choosing the project

Run it inside a project folder, or point at one from anywhere with `--kicad-repo` (short: `-C`):

```sh
kigit -C ~/boards/owl HEAD~1                 # finds the board in subfolders
kigit -C path/to/board.kicad_pro HEAD~1      # a .kicad_pro or .kicad_pcb works too
```

## Common options

| Option | What it does |
| --- | --- |
| `-o FILE` | Write the page here (`-o -` for stdout) |
| `-n` | Don't open a browser |
| `-s`, `--stats` | Print every changed net (and cosmetic schematic changes) |
| `--json` | Write the data as JSON instead of the page |
| `--silkscreen` | Compare and draw silkscreen |
| `--source` | Add the [source panel](source-panel.md) |
| `--files OLD NEW` | Compare two files, no git needed |
| `--3d [REV] -o FILE.glb` | The board at REV (default: working tree) as a 3D model, made by KiCad ([3D View](3d-view.md#from-the-command-line)) |
| `--render -o FILE.png` | A picture of the board on disk, made by KiCad |
| `-V` | Print the log to the console, with debug lines |
| `--console-level LEVEL` | What the console shows of the log: `debug`, `info`, `warning`, `error` or `off` (the default) |
| `--log-level LEVEL` | What the log file keeps (default `debug`: everything) |
| `--log-dir DIR`, `--no-log` | Where the log goes, or no log |

Run `kigit --help` for the full list.

## The example project

```sh
kigit example [DIR]
```

Makes the [example project](../example.md) (a git repository) in DIR (default: `./kigit-example`) and prints its project folder. It won't write over an existing folder.

## Bill of materials

```sh
kigit bom [REV] [PATH] [--json | --csv] [-o FILE]
```

The bill of materials of the schematic (the working tree, or REV): a line per part, with part numbers and Digi-Key, Mouser and LCSC search links. `--write EDITS.json` sets part information fields (MPN, manufacturer...) in the schematic on disk, only those, checked to leave the design as it was, with `--restore` to undo. See [Bill of Materials](bom.md).

## Uninstalling

```sh
kigit uninstall [--yes] [--purge]
```

Removes the kigit you ran: its program, the GUI and the example files (on Linux `bin/kigit`, `share/kigit` and `libexec/kigit` under where you unpacked it; the folders around them stay). It lists them, says what each is, and asks first; `--yes` doesn't ask. `--purge` also removes the [app folder](../app-folder.md) (logs, recent projects, the GUI's Python), listing what's in it first, with a warning if the example project made by the GUI is there. Your projects, and their reviews, notes and discussions, are never touched: they're in each project's `reviews/` folder. On Windows it starts the installer's uninstaller. It does nothing for a kigit built from source.

## The GUI

```sh
kigit gui [FOLDER] [--port N] [--native | --browser]
```

Starts the [GUI](gui.md) in FOLDER (default: here). Started outside a KiCad project, it opens on your recent projects. `--port N` picks the port (default: 8765 or the next free one); It opens in your browser; `--native` opens a window of its own instead.

## Scripting

What the GUI uses, if you want to build on it:

```sh
kigit --projects [--depth N]    # KiCad projects in the folder and below, as JSON
kigit --log [--all | --branch REF ...] [--max N] [--since DATE] [--until DATE] [--kicad-only]
                                # commits (+ uncommitted changes), as JSON: HEAD's,
                                # or every branch and tag (--all), or only the
                                # branches and tags named (--branch, repeatable)
kigit --merge-base A B          # the common ancestor of two revisions, as JSON
                                # (empty if they share no history)
kigit --boards OLD NEW          # the boards in either revision, as JSON
                                # ({path, old, new, status}; LOCAL for the
                                # working tree, untracked boards too)
kigit --3d [REV] -o board.glb  # the board at REV (default: working tree;
                                # REV:PATH picks the exact board) in 3D,
                                # made by kicad-cli (KiCad 8+); prints the path
kigit --3d --disk BOARD.kicad_pcb -o board.glb
                                # the same for a board file on disk, no git
kigit --render -o board.png    # a picture of the board on disk (top view), by kicad-cli
kigit --rewritten HASH...       # still on a branch? if not, commits with the same
                                # author and date (where a rebase put it), as JSON
kigit -n -o - A..B              # the viewer page on stdout
kigit -n --json -o - A..B       # the data on stdout
```

In `--log`'s JSON each commit has `parent` (its first parent), `parents` (all of them), `graph` (its parents after path filtering, for drawing the graph) and `refs` (the branches, remote branches and tags on it). Each commit and `local` have `pcb` and `sch` when they changed the open board or its schematic, and `other_pcb` and `other_sch` when they changed another board or schematic in the project's folder. The top level has `branches` (local branches, remote branches and tags, each with `name`, `full`, `kind`, `hash` and `current`) and `default_branch` (origin's `HEAD`, else origin's `main` or `master`, else local `main` or `master`, else the current branch, else empty).

## Logs

Every run keeps a log named after when it started, in the `log/` folder of kigit's [app folder](../app-folder.md):

| Platform | Default folder |
| --- | --- |
| Linux | `~/.local/state/kigit/log/` |
| Windows | `%LOCALAPPDATA%\kigit\log\` |

`--log-dir DIR` (or the `KIGIT_LOG_DIR` environment variable) puts them elsewhere; `--no-log` writes none.

### Levels

The log file and the console each have their own level. Each level shows itself and everything above it:

| Level | What it has |
| --- | --- |
| `debug` | Each step: the programs run (git, curl, kicad-cli) and how they ended, files read, what each board and schematic holds, lookups, cache hits |
| `info` | What a run did: what it compared, how many changes, files written |
| `warning` | Something to look at (also printed for you) |
| `error` | Why a run failed |
| `off` | Nothing |

- **The file keeps everything (`debug`) by default**, so a log you send in with a problem has the whole story. `--log-level` or the `KIGIT_LOG_LEVEL` environment variable keeps less.
- **The console shows nothing by default.** `--console-level info` (or `--log-stderr`) shows what a run did, `-V` (`--console-level debug`) shows every step. `KIGIT_CONSOLE_LEVEL` sets it for every run.

Logs never hold your API keys: only whether one is set, and where it's kept.

### Sending a log

When something goes wrong, the latest log in the folder above has everything about it. Send it along with what you did; anything in it that you'd rather not share (folder names, part numbers) can be removed first.
