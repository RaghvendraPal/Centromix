import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..core import skills
from ..core.auth import require_admin
from .schemas import ADMIN_ONLY, Out, errors

router = APIRouter(prefix="/skills", tags=["skills"], dependencies=[Depends(require_admin)], responses=ADMIN_ONLY)


class SkillOut(Out):
    id: str
    title: str
    description: str = Field(description="When to use it. The intent router reads this to decide whether the skill fits a request.")
    instructions: str = Field(description="The playbook the model follows when the skill is chosen.")
    applies_to: list[str] = Field(description="Words matched against agent ids (for example `jira`); `*` means any integration.")
    builtin: bool
    enabled: bool
    overridden: bool = Field(description="True for a built-in skill whose text was changed.")


class SkillIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"title": "Weekly status", "description": "Write my weekly status update",
        "instructions": "Collect my closed Jira issues and my Webex decisions of the week and write five bullet points.",
        "applies_to": ["*"], "enabled": True}]})
    title: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=10, max_length=400)
    instructions: str = Field(min_length=10, max_length=8000)
    applies_to: list[str] = Field(default_factory=lambda: ["*"])
    enabled: bool = True


@router.get("", response_model=list[SkillOut], summary="List skills",
            description="**Admin.** Built-in and custom skills. Skills are playbooks the assistant follows for a kind of task.")
def list_skills():
    return skills.all_skills()


@router.put("/{skill_id}", response_model=list[SkillOut], responses=errors(422), summary="Create or change a skill",
            description="**Admin.** Creates a custom skill, or overrides a built-in one (same id). The id is lowercase letters, "
                        "digits and dashes.")
def put_skill(skill_id: str, body: SkillIn):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,48}", skill_id):
        raise HTTPException(422, "the skill id must be 2-49 characters: lowercase letters, digits and dashes")
    skills.upsert(skill_id, body.model_dump())
    return skills.all_skills()


@router.delete("/{skill_id}", response_model=list[SkillOut], summary="Delete or reset a skill",
               description="**Admin.** Deletes a custom skill, or resets a built-in skill to its original text and enables it.")
def delete_skill(skill_id: str):
    skills.delete(skill_id)
    return skills.all_skills()
