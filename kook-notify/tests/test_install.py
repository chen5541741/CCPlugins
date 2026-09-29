"""Install/reinstall/uninstall in an isolated CODEX_HOME; no user config changes."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


def main():
    repository = Path(__file__).resolve().parents[2]
    root = Path(tempfile.mkdtemp(prefix="kook-install-"))
    home = root / "home"
    home.mkdir()
    stage = root / "marketplace"
    shutil.copytree(repository / "kook-notify", stage / "kook-notify",
                    ignore=shutil.ignore_patterns(".env", "__pycache__", "tests"))
    catalog = stage / ".agents/plugins/marketplace.json"
    catalog.parent.mkdir(parents=True)
    shutil.copyfile(repository / ".agents/plugins/marketplace.json", catalog)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("KOOK_", "CODEX_", "OPENAI_"))}
    env["CODEX_HOME"] = str(home)
    git_mode = "--git" in sys.argv
    server = None

    def git(*args):
        subprocess.run(["git", "-c", "core.hooksPath=/nonexistent-kook-probe-hooks",
                        "-c", "user.name=Kook Probe", "-c", "user.email=probe@example.invalid", *args],
                       cwd=stage, env=env, capture_output=True, check=True)

    def snapshot():
        git("add", ".")
        git("commit", "-m", "Synthetic plugin snapshot")
        git("update-server-info")

    source = str(stage)
    if git_mode:
        git("init")
        snapshot()
        class QuietHandler(SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(root)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        source = f"http://127.0.0.1:{server.server_port}/marketplace/.git"

    def run(*args):
        result = subprocess.run([shutil.which("codex"), "plugin", *args, "--json"], env=env,
                                cwd=root, capture_output=True, timeout=45)
        if result.returncode:
            raise RuntimeError(result.stderr.decode(errors="replace"))
        return json.loads(result.stdout)

    print("Isolated install:", root, flush=True)
    added = run("marketplace", "add", source)
    assert added["marketplaceName"] == "MSPlugins", added
    installed = run("add", "kook-notify@MSPlugins")
    print("Installed:", installed, flush=True)
    installed_path = Path(installed["installedPath"])
    assert (installed_path / "hooks/codex.json").is_file()
    assert json.loads((installed_path / ".codex-plugin/plugin.json").read_text())["hooks"] == "./hooks/codex.json"
    listed = run("list", "--marketplace", "MSPlugins")
    assert any(p["enabled"] for p in listed["installed"]), listed
    # Prove reinstall refreshes same-version content, not just the version label.
    marker = stage / "kook-notify/reinstall-marker.txt"
    marker.write_text("new content", encoding="utf-8")
    if git_mode:
        snapshot()
        upgrade = run("marketplace", "upgrade", "MSPlugins")
        assert not upgrade.get("errors"), upgrade
    again = run("add", "kook-notify@MSPlugins")
    refreshed = (Path(again["installedPath"]) / marker.name).exists()
    print("Same-version reinstall refresh:", refreshed, flush=True)
    if not refreshed:
        for manifest in [stage / "kook-notify/.codex-plugin/plugin.json"]:
            content = json.loads(manifest.read_text())
            content["version"] = "0.2.0+codex.probe"
            manifest.write_text(json.dumps(content), encoding="utf-8")
        if git_mode:
            snapshot()
            run("marketplace", "upgrade", "MSPlugins")
        again = run("add", "kook-notify@MSPlugins")
        assert (Path(again["installedPath"]) / marker.name).exists(), "Versioned reinstall did not refresh"
        print("Cachebuster reinstall refresh: True", flush=True)
    run("remove", "kook-notify@MSPlugins")
    assert not run("list", "--marketplace", "MSPlugins")["installed"]
    run("marketplace", "remove", "MSPlugins")
    if server:
        server.shutdown()
    print("PASS: isolated marketplace/install/reinstall/uninstall", flush=True)


if __name__ == "__main__":
    main()
