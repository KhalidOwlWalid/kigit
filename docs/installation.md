# Installation

## Requirements

- **git** on your PATH ([Git for Windows](https://git-scm.com/download/win) on Windows)
- Windows 10/11, Linux x86-64 (Ubuntu 22.04+, Debian 12+, Fedora 36+ or similar), or macOS on Apple Silicon (deployment target macOS 11.0; tested on a recent macOS)

## Windows

1. Download `kigit-<version>-setup.exe` from the [Releases](https://github.com/KhalidOwlWalid/kigit/releases) page.
2. Run it. No admin rights are needed.

It adds `kigit` to your PATH and a **kigit** entry to the Start menu that opens the GUI. 

!!! warning Slow Initial Start
    The first `kigit gui` takes about a minute, since it grabs Python and the GUI's
    packages. After that, it's instant. (The command line doesn't need any of that, so it's
    quick from the start.)


To uninstall, use **Apps & features** (or **Installed apps**) in Windows Settings, or run `kigit uninstall` (which starts the same uninstaller). It leaves kigit's [app folder](app-folder.md) (`%LOCALAPPDATA%\kigit`: logs, recent projects, the GUI's Python); delete it too if you like.

!!! tip "Portable"
    The Releases page also has a zip. Unzip it anywhere and run `bin\kigit.exe`.

## Linux

Download `kigit-<version>-linux-x86_64.tar.gz` from the [Releases](https://github.com/KhalidOwlWalid/kigit/releases) page and unpack it into `~/.local`:

```sh
tar -xzf kigit-*-linux-x86_64.tar.gz -C ~/.local --strip-components=1
kigit --version    # ~/.local/bin must be on your PATH (it is on most distros)
kigit --help # Shows all optional commands and some example
kigit gui # Launches the GUI for kigit
```

It brings its own copy of uv for the GUI (in `~/.local/libexec/kigit`), so a uv you already have isn't touched.

To uninstall:

```sh
kigit uninstall            # lists what it removes and asks first
kigit uninstall --purge    # also the app folder (logs, recent projects, the GUI's Python)
```

It removes only kigit's own files (`~/.local/bin/kigit`, `~/.local/share/kigit`, `~/.local/libexec/kigit`), whichever folder you unpacked it into.

See [App Folder](app-folder.md) for what's in that last one.

## macOS

Download `kigit-<version>-macos-arm64.tar.gz` from the [Releases](https://github.com/KhalidOwlWalid/kigit/releases) page. It's an Apple Silicon (arm64) build: there's no Intel build (Intel Macs can build from source, untested). The deployment target is macOS 11.0, but it has only been tested on a recent macOS.

The binaries aren't signed or notarised by Apple, so a tarball downloaded with a browser is quarantined and Gatekeeper blocks the binaries inside it. Clear the quarantine attribute on the tarball *before* unpacking (whether with `tar` or by double-clicking in Finder — it otherwise carries over to the unpacked files):

```sh
xattr -d com.apple.quarantine kigit-*-macos-arm64.tar.gz   # skip if you downloaded with curl
mkdir -p ~/.local
tar -xzf kigit-*-macos-arm64.tar.gz -C ~/.local --strip-components=1
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc   # ~/.local/bin isn't on PATH by default
```

`~/.local` may not exist yet, hence `mkdir -p`. Restart your terminal (or run `source ~/.zshrc`), then `kigit --version`. The layout is the same as the Linux download (`bin/kigit`, `share/kigit`, and its own uv in `libexec/kigit`).

To uninstall, follow the [Linux section](#linux): `kigit uninstall` and `kigit uninstall --purge` work the same way here.

## Build from source

Needs a C++20 compiler and CMake 3.16+. The libraries (nlohmann_json, spdlog, doctest) are git submodules:

```sh
git clone --recursive https://github.com/KhalidOwlWalid/kigit.git
cd kigit
cmake -S . -B build
cmake --build build -j
cmake --install build --prefix ~/.local    # optional
```

On Windows, MSVC (Visual Studio 2022) and MinGW-w64 GCC 11+ both work:

```bat
cmake -S . -B build
cmake --build build --config Release
build\Release\kigit.exe gui
```

The GUI also needs [uv](https://docs.astral.sh/uv/) on your PATH when built from source.
