"""Run a packaged binary against the real public preset, never a real Steam account."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def main(binary: Path) -> None:
    binary = binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="metagrid-smoke-") as tmp:
        # A frozen binary keeps its state next to the executable; isolate that too.
        binary = Path(shutil.copy2(binary, Path(tmp) / "metagrid-check.exe"))
        steam = Path(tmp) / "Steam"
        accounts = [steam / "userdata" / uid / "570" / "remote" / "cfg"
                    for uid in ("12345", "54321")]
        for cfg in accounts:
            cfg.mkdir(parents=True)
        old = b'{"configs":[],"version":3}'
        name = "hero_grid_config.json"
        backup = "hero_grid_config_backup.json"
        (accounts[0] / name).write_bytes(old)
        subprocess.run([str(binary), "--steam-path", str(steam)], check=True, timeout=120)
        first, second = [json.loads((cfg / name).read_bytes()) for cfg in accounts]
        assert first == second and first["version"] == 3, "Different or invalid game files"
        roles = {c["config_name"].split(" - ")[-1] for c in first["configs"]}
        assert {"All Roles", "Carry", "Mid", "Offlane", "Support", "Hard Support"} <= roles, roles
        assert (accounts[0] / backup).read_bytes() == old, "Original was not backed up"
        assert not (accounts[1] / backup).exists(), "Backup created without an original"
        # --auto should see the successful run and skip before resolving Steam.
        subprocess.run([str(binary), "--auto", "--steam-path", str(steam / "missing")],
                       check=True, timeout=120)
        print(f"Packaged live smoke passed: {len(first['configs'])} grids, 2 temporary accounts, "
              "backup and automatic skip verified.")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
