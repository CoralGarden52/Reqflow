# -*- coding: utf-8 -*-
"""
@author:evelyn(2193436736@qq.com)
@description: Skills module for ReqFlow.

Agent Skill is an approach proposed by Anthropic to improve agent capabilities on specific tasks.
Skills are not code-level extensions, but text instructions injected into the system prompt,
allowing the LLM to read and follow the instructions to complete tasks.

This module provides:
- Skill: Data class representing a loaded skill
- SkillRegistry: Registry for managing loaded skills
- SkillLoader: Discovers and loads skills from standard directories

Search paths (in priority order):
1. .claude/skills (project-level)
2. .reqflow/skills (project-level)
3. ~/.claude/skills (user-level)
4. ~/.reqflow/skills (user-level)
5. reqflow/skills/bundled (package; CLI/gateway only; SDK omits)

Usage:
    from reqflow.skills import load_skills, load_system_skills, get_available_skills, register_skill

    # SDK: user/project skills only
    registry = load_skills()

    # CLI/gateway: also load the package bundled skills
    registry = load_system_skills()

    # Get all available skills
    skills = get_available_skills()

    # Register a single skill
    skill = register_skill("./my-skills/web-research")

Reference: https://claude.com/blog/skills
"""

from reqflow.skills.skill import Skill
from reqflow.skills.skill_registry import (
    SkillRegistry,
    get_skill_registry,
    reset_skill_registry,
)
from reqflow.skills.skill_loader import (
    SkillLoader,
    load_skills,
    load_system_skills,
    get_available_skills,
    register_skill,
    register_skills,
    list_skill_files,
    read_skill_file,
)
from reqflow.skills.installer import install_skills, list_installed_skills, remove_skill
from reqflow.skills.curator import (
    SkillCurator,
    SkillReport,
    SkillIssue,
)

__all__ = [
    "Skill",
    "SkillCurator",
    "SkillReport",
    "SkillIssue",
    "SkillRegistry",
    "get_skill_registry",
    "reset_skill_registry",
    "SkillLoader",
    "load_skills",
    "load_system_skills",
    "get_available_skills",
    "register_skill",
    "register_skills",
    "install_skills",
    "list_installed_skills",
    "remove_skill",
    "list_skill_files",
    "read_skill_file",
]
