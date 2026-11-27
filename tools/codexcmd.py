"""The `codex exec` command line shared by the batch scripts (summarize, math_rewrite, audit_llm, date_digests).

Each call is a fresh Codex session, and by default every session starts all the MCP servers listed in
~/.codex/config.toml. With 30-odd sessions at a time those servers (mostly Node processes, restarted with
every call) took the Mac's load average past 100 on 2026-11-27, so they are switched off here: the batch
prompts never use tools.

When Codex is installed with npm, `codex` is a Node script that only starts the native binary, so each
session costs an extra Node process (~45 MB). The native binary is called directly instead, with the two
environment variables the launcher would set.

Features that a text-only prompt never needs (browser and computer use, apps and plugins, hooks, the
login-shell snapshot ...) are switched off as well: measured 2026-11-27 with three calls each, a trivial
prompt took 43-51 seconds with them and 18-26 seconds without.
"""
import os
import platform
import re
import shutil
import subprocess

CONFIG = os.path.join(os.environ.get('CODEX_HOME', os.path.expanduser('~/.codex')), 'config.toml')
NPM_PLATFORM = {('Darwin', 'arm64'): ('aarch64-apple-darwin', 'darwin-arm64'),
                ('Darwin', 'x86_64'): ('x86_64-apple-darwin', 'darwin-x64'),
                ('Linux', 'x86_64'): ('x86_64-unknown-linux-musl', 'linux-x64'),
                ('Linux', 'aarch64'): ('aarch64-unknown-linux-musl', 'linux-arm64')}


def mcp_off():
    """-c overrides that disable every MCP server in the Codex config."""
    try:
        with open(CONFIG) as f:
            names = re.findall(r'^\[mcp_servers\.([^\].]+)\]', f.read(), re.M)
    except OSError:
        return []
    out = []
    for name in names:
        out += ['-c', 'mcp_servers.%s.enabled=false' % name]
    return out


def codex_binary():
    """The native codex behind npm's launcher (setting the launcher's environment), or plain 'codex'."""
    launcher = shutil.which('codex')
    plat = NPM_PLATFORM.get((platform.system(), platform.machine()))
    if not launcher or not plat:
        return 'codex'
    script = os.path.realpath(launcher)
    if not script.endswith(os.path.join('bin', 'codex.js')):
        return launcher
    root = os.path.dirname(os.path.dirname(script))
    triple, package = plat
    for vendor in (os.path.join(root, 'node_modules', '@openai', 'codex-' + package, 'vendor'),
                   os.path.join(root, 'vendor')):
        exe = os.path.join(vendor, triple, 'bin', 'codex')
        if os.access(exe, os.X_OK):
            os.environ['CODEX_MANAGED_PACKAGE_ROOT'] = root
            os.environ['CODEX_MANAGED_BY_NPM'] = '1'
            return exe
    return launcher


CODEX = codex_binary()
NOT_NEEDED = ('apps browser_use browser_use_external browser_use_full_cdp_access code_mode_host computer_use goals '
              'guardian_approval hooks image_generation in_app_browser multi_agent plugins remote_plugin '
              'shell_snapshot skill_mcp_dependency_install skill_search tool_suggest workspace_dependencies').split()


def features_off():
    """--disable for each feature in NOT_NEEDED that this Codex version knows."""
    try:
        listing = subprocess.run([CODEX, 'features', 'list'], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    known = {line.split()[0] for line in listing.splitlines() if line.strip()}
    return [a for name in NOT_NEEDED if name in known for a in ('--disable', name)]


OVERRIDES = None


def codex_cmd(model, effort, out_file):
    """codex exec reading the prompt from stdin and writing the last message to out_file."""
    global OVERRIDES
    if OVERRIDES is None:
        OVERRIDES = mcp_off() + features_off()
    return ([CODEX, 'exec', '--skip-git-repo-check', '--ephemeral', '-s', 'read-only', '-m', model,
             '-c', 'model_reasoning_effort="%s"' % effort] + OVERRIDES + ['-o', out_file, '-'])
