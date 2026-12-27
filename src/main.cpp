// kigit: per-net visual diff of a KiCad board between two git revisions.
// Reads the command line, starts the session log and runs the command
// (src/commands/).
#include "commands/commands.hpp"
#include "commands/common.hpp"
#include "commands/options.hpp"
#include "utils/log.hpp"
#include "utils/platform.hpp"

#include <spdlog/spdlog.h>

#include <chrono>
#include <filesystem>
#include <iostream>
#include <string>

namespace fs = std::filesystem;
using namespace kigit;

namespace {

// An error in the log on one line: a log line's continuation has no
// timestamp, so the GUI (which hides log lines by theirs) would show it again.
void log_error(const std::exception& e) {
    std::string one = e.what();
    for (auto& c : one)
        if (c == '\n' || c == '\r') c = ' ';
    spdlog::error("{}", one);
}

int run(int argc, char** argv) {
    if (argc >= 2 && std::string(argv[1]) == "bom") {
        try {
            return cmd::run_bom(argc - 2, argv + 2);
        } catch (const std::exception& e) {
            std::cerr << "kigit: " << e.what() << "\n";
            log_error(e);
            return 1;
        }
    }
    cmd::Options o;
    if (auto code = cmd::parse_options(argc, argv, o)) return *code;
    try {
        fs::path project = cmd::project_dir(o);
        if (o.projects_mode) return cmd::run_projects(project, o.projects_depth);
        if (o.rewritten_mode) return cmd::run_rewritten(o, project);
        if (!o.merge_base.empty()) return cmd::run_merge_base(o, project);
        if (!o.boards.empty()) return cmd::run_boards(o, project);
        if (o.board3d_mode) return cmd::run_board3d(o, project);
        if (o.render_mode) return cmd::run_render(o, project);
        if (o.log_mode && !o.files_mode) return cmd::run_history(o, project);
        return cmd::run_diff(o, project);
    } catch (const std::exception& e) {
        std::cerr << "kigit: " << e.what() << "\n";
        log_error(e);
        return 1;
    }
}

// Logging options, read before anything else so the whole run is logged.
logging::Options log_options(int argc, char** argv) {
    logging::Options o = logging::from_args(argc, argv);
    o.dir = o.dir.empty() ? "" : cmd::expand_home(o.dir);
    o.file = o.file.empty() ? "" : cmd::expand_home(o.file);
    return o;
}

} // namespace

int main(int argc, char** argv) {
    if (argc >= 2 && std::string(argv[1]) == "gui") return cmd::run_gui(argv[0], argc - 2, argv + 2);
    if (argc >= 2 && std::string(argv[1]) == "uninstall") {
        // No session log: the app folder it goes to may be what's removed.
        logging::Options lo;
        lo.enabled = false;
        logging::start(lo);
        int code = cmd::run_uninstall(argv[0], argc - 2, argv + 2);
        logging::stop();
        return code;
    }
    if (argc >= 2 && std::string(argv[1]) == "example") {
        logging::Options lo;
        lo.enabled = false;
        logging::start(lo);
        int code = cmd::run_example(argv[0], argc - 2, argv + 2);
        logging::stop();
        return code;
    }

    logging::Options lo;
    try {
        lo = log_options(argc, argv);
    } catch (const std::invalid_argument& e) {
        std::cerr << "kigit: " << e.what() << "\n";
        return 2;
    }
    std::string log_path = logging::start(lo);
    std::string args = platform::command_line(std::vector<std::string>(argv + 1, argv + argc));
    std::error_code ec;
    // Appending to someone else's log (the GUI's session): this run is one
    // step in that session, not a session of its own.
    bool step = !lo.file.empty();
    if (step) spdlog::info("run: $ kigit {}", args);
    else spdlog::info("session start: kigit {} | cwd {} | $ kigit {}", KIGIT_VERSION, fs::current_path(ec).string(), args);
    if (!step) spdlog::info("system: {}", platform::system_name());
    if (!log_path.empty()) spdlog::debug("log file: {}", log_path);

    auto started = std::chrono::steady_clock::now();
    int code = run(argc, argv);
    double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - started).count();
    if (step) spdlog::info("done: exit {} in {:.0f} ms", code, ms);
    else spdlog::info("session end: exit {} after {:.0f} ms", code, ms);
    logging::stop();
    return code;
}
