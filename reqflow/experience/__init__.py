# -*- coding: utf-8 -*-
"""
@author:evelyn(2193436736@qq.com)
@description: 
Experience system for self-evolution.

Four-layer decomposition:
- ExperienceEventStore: append-only raw event persistence (events.jsonl)
- ExperienceCompiler: pure/stateless compiler (raw events/errors -> compiled cards)
- CompiledExperienceStore: compiled card CRUD, lifecycle, retrieval, sync
- SkillEvolutionManager: experience -> skill upgrade pipeline
"""
from reqflow.experience.event_store import ExperienceEventStore
from reqflow.experience.compiler import ExperienceCompiler
from reqflow.experience.compiled_store import CompiledExperienceStore
from reqflow.experience.skill_upgrade import SkillEvolutionManager
from reqflow.experience.skill_lifecycle_hooks import (
    SkillLifecycleHooks,
    NoopSkillLifecycleHooks,
)

__all__ = [
    "ExperienceEventStore",
    "ExperienceCompiler",
    "CompiledExperienceStore",
    "SkillEvolutionManager",
    "SkillLifecycleHooks",
    "NoopSkillLifecycleHooks",
]
