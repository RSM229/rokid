"""WorkRecord 纯构造（从 agent_tools 拆出）。

输入是显式 Draft，不读 args/ctx，不做 DB。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from app.models.work_record import WorkRecord, WorkRecordStatus


@dataclass(frozen=True)
class WorkRecordDraft:
    record_type: str
    creator_id: int
    project_id: int | None
    record_date: date
    section: str | None
    location: str | None
    work_content: str | None
    weather: str | None
    problems: str
    treatment: str
    worker_count: int | None
    inspection_start_time: datetime | None
    inspection_end_time: datetime | None
    station_process: str | None
    station_location: str | None
    station_content: str | None
    station_supervision_status: str | None
    station_conclusion: str | None
    station_start_time: datetime | None
    station_end_time: datetime | None
    acceptance_result: str | None
    inspection_photos: list[str] | None
    witness_photos: list[str] | None
    acceptance_participants: str | None
    acceptance_basis: str
    witness_material_name: str | None
    witness_material_spec: str | None
    witness_quantity: str
    witness_unit: str
    witness_cert_no: str
    content_json: dict[str, Any]


def build_work_record(draft: WorkRecordDraft) -> WorkRecord:
    return WorkRecord(
        record_type=draft.record_type,
        status=WorkRecordStatus.DRAFT.value,
        creator_id=draft.creator_id,
        project_id=draft.project_id,
        section=draft.section,
        location=draft.location,
        work_content=draft.work_content,
        weather=draft.weather,
        problems=draft.problems,
        treatment=draft.treatment,
        worker_count=draft.worker_count,
        record_date=draft.record_date,
        inspection_start_time=draft.inspection_start_time,
        inspection_end_time=draft.inspection_end_time,
        station_process=draft.station_process,
        station_location=draft.station_location,
        station_content=draft.station_content,
        station_supervision_status=draft.station_supervision_status,
        station_conclusion=draft.station_conclusion,
        station_start_time=draft.station_start_time,
        station_end_time=draft.station_end_time,
        acceptance_result=draft.acceptance_result,
        inspection_photos=draft.inspection_photos,
        witness_photos=draft.witness_photos,
        acceptance_participants=draft.acceptance_participants,
        acceptance_basis=draft.acceptance_basis,
        witness_material_name=draft.witness_material_name,
        witness_material_spec=draft.witness_material_spec,
        witness_quantity=draft.witness_quantity,
        witness_unit=draft.witness_unit,
        witness_cert_no=draft.witness_cert_no,
        content_json=draft.content_json,
    )
