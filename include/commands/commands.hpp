#pragma once
// The kigit commands. Each returns the process exit code; errors are thrown.
#include "commands/options.hpp"

#include <filesystem>

namespace kigit::cmd {

// Compare two revisions (or two files with --files) and write the viewer or
// JSON; also --check-netlist.
int run_diff(const Options& o, const std::filesystem::path& project);
// `kigit --log`: the project's history as JSON.
int run_history(const Options& o, const std::filesystem::path& project);
// `kigit --boards OLD NEW`: board paths and content changes as JSON.
int run_boards(const Options& o, const std::filesystem::path& project);
// `kigit --rewritten HASH...`: where rewritten commits went, as JSON.
int run_rewritten(const Options& o, const std::filesystem::path& project);
// `kigit --merge-base A B`: the common ancestor as JSON.
int run_merge_base(const Options& o, const std::filesystem::path& project);
// `kigit --3d [REV]`: the board as a 3D model (.glb), made by kicad-cli.
int run_board3d(const Options& o, const std::filesystem::path& project);
// `kigit --render -o board.png`: a picture of the board on disk, by kicad-cli.
int run_render(const Options& o, const std::filesystem::path& project);
// `kigit --projects`: KiCad projects in a folder as JSON.
int run_projects(const std::filesystem::path& dir, int depth);
// `kigit example [DIR]`: the example project's git repository, to try kigit on.
int run_example(const char* argv0, int argc, char** argv);

// `kigit bom [REV] [PATH] [--json | --csv]`: the bill of materials.
int run_bom(int argc, char** argv);

// `kigit uninstall [--yes] [--purge]`: removes this installed copy of kigit.
int run_uninstall(const char* argv0, int argc, char** argv);
// `kigit gui [args]`: the desktop app.
int run_gui(const char* argv0, int argc, char** argv);

} // namespace kigit::cmd
