"""팀 컨벤션 설정 파일 `.ai-gitgen.json` (보너스 2·3).

YAML 이 아니라 JSON 인 이유: 파이썬 표준 라이브러리에 YAML 해석기가 없다(PyYAML 은 외부 패키지).
TOML(tomllib)은 3.11 부터라 「Python 3.10 이상」 조건에서 못 쓴다. JSON 은 3.10 에서도 `json` 하나로 읽힌다.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_FILE = ".ai-gitgen.json"

KNOWN_TOP = {"convention", "safe_mode", "$comment"}
KNOWN_CONVENTION = {"commit_types", "rules", "pr_checklist", "$comment"}
KNOWN_SAFE = {"enabled", "max_files", "max_lines", "mask_patterns", "$comment"}


class ConfigError(Exception):
    """설정 파일을 읽지 못했거나 값이 틀렸다."""


@dataclass
class Convention:
    commit_types: Tuple[str, ...] = ()  # 비면 기본(feat/fix/…) — 검사하지 않음
    rules: List[str] = field(default_factory=list)  # 프롬프트 [문체] 에 덧붙일 문장
    pr_checklist: List[str] = field(default_factory=list)  # PR 본문 끝 `## Checklist`


@dataclass
class SafeSettings:
    enabled: bool = False
    max_files: Optional[int] = None
    max_lines: Optional[int] = None
    mask_patterns: List[str] = field(default_factory=list)


@dataclass
class Config:
    path: Optional[str] = None
    convention: Convention = field(default_factory=Convention)
    safe: SafeSettings = field(default_factory=SafeSettings)
    warnings: List[str] = field(default_factory=list)


def _str_list(value: Any, where: str) -> List[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ConfigError(f"{where} 는 빈칸 아닌 문자열 목록이어야 합니다")
    return [v.strip() for v in value]


def _positive_int(value: Any, where: str) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigError(f"{where} 는 1 이상의 정수여야 합니다")
    return value


def _unknown(data: Dict[str, Any], known: set, where: str) -> List[str]:
    return [f"{where}의 모르는 키 `{k}` 는 무시합니다(오타인지 확인)" for k in data if k not in known]


def parse(data: Any, path: Optional[str] = None) -> Config:
    if not isinstance(data, dict):
        raise ConfigError("설정 파일 맨 바깥은 { … } 객체여야 합니다")
    cfg = Config(path=path)
    cfg.warnings += _unknown(data, KNOWN_TOP, "최상위")

    # `or {}` 로 받으면 `"convention": []`·`false` 가 조용히 빈 설정이 된다(OCR 2차) — 키가 없을 때만 기본값.
    conv = data.get("convention", {})
    if not isinstance(conv, dict):
        raise ConfigError("convention 은 객체여야 합니다")
    cfg.warnings += _unknown(conv, KNOWN_CONVENTION, "convention")
    if "commit_types" in conv:
        types = _str_list(conv["commit_types"], "convention.commit_types")
        if any(":" in t or " " in t for t in types):
            raise ConfigError("convention.commit_types 에는 `Feat` 처럼 이름만 씁니다(콜론·빈칸 없이)")
        cfg.convention.commit_types = tuple(types)
    if "rules" in conv:
        cfg.convention.rules = _str_list(conv["rules"], "convention.rules")
    if "pr_checklist" in conv:
        cfg.convention.pr_checklist = _str_list(conv["pr_checklist"], "convention.pr_checklist")

    safe = data.get("safe_mode", {})
    if not isinstance(safe, dict):
        raise ConfigError("safe_mode 는 객체여야 합니다")
    cfg.warnings += _unknown(safe, KNOWN_SAFE, "safe_mode")
    enabled = safe.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ConfigError("safe_mode.enabled 는 true 또는 false 여야 합니다")
    cfg.safe.enabled = enabled
    cfg.safe.max_files = _positive_int(safe.get("max_files"), "safe_mode.max_files")
    cfg.safe.max_lines = _positive_int(safe.get("max_lines"), "safe_mode.max_lines")
    if "mask_patterns" in safe:
        cfg.safe.mask_patterns = _str_list(safe["mask_patterns"], "safe_mode.mask_patterns")
    return cfg


def load(cwd: str, explicit: Optional[str] = None) -> Config:
    """`--config` 로 준 파일, 없으면 저장소 루트의 `.ai-gitgen.json`. 둘 다 없으면 기본값."""
    path = explicit or os.path.join(cwd, DEFAULT_FILE)
    if not os.path.isabs(path):
        path = os.path.join(cwd, path)
    if not os.path.exists(path):
        if explicit:
            raise ConfigError(f"설정 파일이 없습니다: {explicit}")
        return Config()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except UnicodeDecodeError as exc:
        raise ConfigError(f"{os.path.basename(path)} 이 UTF-8 글자가 아닙니다 — UTF-8 로 저장하세요") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{os.path.basename(path)} {exc.lineno}행 {exc.colno}열 JSON 형식 오류: {exc.msg}") from exc
    except OSError as exc:
        raise ConfigError(f"설정 파일을 열 수 없습니다: {exc}") from exc
    return parse(data, path)
