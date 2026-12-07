"""Static source parsing and dual-granularity dependency mapping."""

from app.analysis.code_health import compute_code_health
from app.analysis.dependency_mapper import (
    DependencyMapResult,
    build_dependency_maps,
    discover_modules,
    persist_dependencies_and_fts,
)
from app.analysis.import_parsers import ParsedFileInfo, parse_source_file

__all__ = [
    "DependencyMapResult",
    "ParsedFileInfo",
    "build_dependency_maps",
    "compute_code_health",
    "discover_modules",
    "parse_source_file",
    "persist_dependencies_and_fts",
]
