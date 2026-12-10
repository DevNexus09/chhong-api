"""Compiled rules keyed by their exact text: in memory, and in $DATA_DIR/rule_cache.json.

The seed file (app/compiler/seed_cache.json, the Night 0 texts) is loaded on top of the
saved file. Only validated compiles are stored. The file is written atomically.
"""

import copy
import json
import logging
import os
from pathlib import Path

from app.compiler.settings import setting

log = logging.getLogger("compiler")

SEED_PATH = Path(__file__).with_name("seed_cache.json")
FILE_NAME = "rule_cache.json"


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        log.warning("compiler: cannot read %s: %s", path, error)
        return {}
    return data if isinstance(data, dict) else {}


class RuleCache:
    def __init__(self, path: Path, seed_path: Path = SEED_PATH):
        self.path = path
        self.entries = {**_read(path), **_read(seed_path)}

    def get(self, text: str) -> dict | None:
        """A private copy of the compiled rule for this exact text, or None."""
        compiled = self.entries.get(text)
        return copy.deepcopy(compiled) if compiled is not None else None

    def put_many(self, compiled: dict[str, dict]) -> None:
        """Store validated compiles by text, then write the file once."""
        if compiled:
            self.entries.update(copy.deepcopy(compiled))
            self._save()

    def _save(self) -> None:
        temporary = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(self.entries, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as error:
            log.warning("compiler: cannot write %s: %s", self.path, error)


_cache: RuleCache | None = None


def rule_cache() -> RuleCache:
    """The process-wide cache, loaded on first use."""
    global _cache
    if _cache is None:
        _cache = RuleCache(Path(setting("DATA_DIR")) / FILE_NAME)
    return _cache
