"""业务签认位置、岗位与提交校验。签认必须使用本人签章和密码。"""
import enum
from fastapi import HTTPException
from sqlalchemy import select
from app.models.document_signoff import DocumentSignoff
from app.models.project_member import ProjectMember
from app.models.user import UserRole

class SignoffSlot(str, enum.Enum):
    INSPECTOR = "inspector"
    REVIEWER = "reviewer"
    SUPERVISOR = "supervisor"
    CHIEF = "chief"
    ACCEPTOR = "acceptor"
    PROJECT_SEAL = "project_seal"


SENIOR_ROLES = frozenset({
    UserRole.CHIEF_SUPERVISOR.value, UserRole.DEPUTY_CHIEF.value,
})
PROFESSIONAL_ROLES = SENIOR_ROLES | {UserRole.SPECIAL_SUPERVISOR.value}

SLOTS = {
    SignoffSlot.INSPECTOR.value: ("检查/记录人", "bottom-left"),
    SignoffSlot.REVIEWER.value: ("复核人", "bottom-right"),
    SignoffSlot.SUPERVISOR.value: ("专业监理工程师", "bottom-left"),
    SignoffSlot.CHIEF.value: ("总监理工程师或代表", "bottom-right"),
    SignoffSlot.ACCEPTOR.value: ("验收人", "bottom-left"),
    SignoffSlot.PROJECT_SEAL.value: ("项目监理机构用章", "top-right"),
}


def required_slots_for(doc):
    # 用户明确选择保留既有表式的必签要求（2026-10-12）。
    form_code = getattr(doc, "form_code", None)
    if form_code in {"gdaq_30306_weida", "gdaq_30305_qizhong"}:
        return {SignoffSlot.SUPERVISOR.value}
    if form_code == "witness_record":
        return {SignoffSlot.INSPECTOR.value}
    if doc.doc_type == "验收记录":
        return {SignoffSlot.ACCEPTOR.value}
    if form_code == "gd_b_220_rizhi":
        return {SignoffSlot.INSPECTOR.value}
    if form_code == "gd_b_221_yuebao":
        return {SignoffSlot.CHIEF.value, SignoffSlot.PROJECT_SEAL.value}
    if doc.doc_type in ("旁站记录", "巡视记录"):
        return {SignoffSlot.INSPECTOR.value}
    if doc.doc_type == "平行检查记录":
        return {SignoffSlot.INSPECTOR.value}
    if doc.doc_type == "监理日志":
        return {SignoffSlot.INSPECTOR.value}
    if form_code in {"gd_b_215_tongzhi", "gdaq_30308_yinhuan"} or "通知单" in doc.doc_type:
        # 通知单的项目章必签；人员签名按表式为“总监（代表）/专业监理工程师”任选其一。
        return {SignoffSlot.PROJECT_SEAL.value}
    return set()


def required_any_slot_groups_for(doc):
    """返回每组至少完成一个的签认槽位。"""
    form_code = getattr(doc, "form_code", None)
    if form_code in {"gd_b_215_tongzhi", "gdaq_30308_yinhuan"} or "通知单" in doc.doc_type:
        return ({SignoffSlot.SUPERVISOR.value, SignoffSlot.CHIEF.value},)
    return ()


def slots_for(doc):
    kind = doc.doc_type
    form_code = getattr(doc, "form_code", None)
    if kind == "监理日记" or form_code == "jianli_riji":
        # 日记是个人当日汇总（.md 文本），不是正式表式文书：无签认槽位。
        return []
    if form_code in {"gdaq_30306_weida", "gdaq_30305_qizhong"}:
        return [SignoffSlot.SUPERVISOR.value, SignoffSlot.CHIEF.value]
    if form_code == "witness_record":
        return [SignoffSlot.INSPECTOR.value]
    if kind == "验收记录":
        return [SignoffSlot.ACCEPTOR.value]
    if form_code == "gd_b_220_rizhi":
        return [SignoffSlot.INSPECTOR.value, SignoffSlot.SUPERVISOR.value, SignoffSlot.CHIEF.value]
    if form_code == "gd_b_221_yuebao":
        return [SignoffSlot.CHIEF.value, SignoffSlot.PROJECT_SEAL.value]
    if kind == "平行检查记录":
        return [SignoffSlot.INSPECTOR.value, SignoffSlot.REVIEWER.value]
    if kind in ("巡视记录", "旁站记录"):
        return [SignoffSlot.INSPECTOR.value]
    if kind == "监理日志":
        return [SignoffSlot.INSPECTOR.value, SignoffSlot.SUPERVISOR.value, SignoffSlot.CHIEF.value]
    if "通知单" in kind:
        return [SignoffSlot.SUPERVISOR.value, SignoffSlot.CHIEF.value, SignoffSlot.PROJECT_SEAL.value]
    return [SignoffSlot.SUPERVISOR.value, SignoffSlot.CHIEF.value]


async def current_signoffs(db, doc):
    return list((await db.execute(select(DocumentSignoff).where(
        DocumentSignoff.document_id == doc.id,
        DocumentSignoff.revision == (doc.content_revision or 1),
    ).order_by(DocumentSignoff.signed_at))).scalars().all())


def current_offline_signoffs(doc) -> dict[str, dict]:
    content = doc.content if isinstance(getattr(doc, "content", None), dict) else {}
    revision = doc.content_revision or 1
    rows = content.get("offline_signoffs")
    if not isinstance(rows, list):
        return {}
    return {
        str(row.get("slot")): row
        for row in rows
        if isinstance(row, dict)
        and row.get("status") == "completed"
        and row.get("mode") == "offline"
        and row.get("revision") == revision
        and row.get("slot")
    }


async def assert_required_signoffs(db, doc):
    signed = {s.slot for s in await current_signoffs(db, doc)}
    signed.update(current_offline_signoffs(doc))
    missing = required_slots_for(doc) - signed
    missing_groups = [group for group in required_any_slot_groups_for(doc) if not signed.intersection(group)]
    if missing or missing_groups:
        labels = [SLOTS[s][0] for s in sorted(missing)]
        labels.extend("/".join(SLOTS[s][0] for s in sorted(group)) + "（任选一人）"
                      for group in missing_groups)
        raise HTTPException(400, "请先完成必签项：" + "、".join(labels))


async def assert_slot_authorized(db, doc, user, slot):
    if slot not in slots_for(doc):
        raise HTTPException(400, "该文书没有此签认位置")
    member = (await db.execute(select(ProjectMember).where(
        ProjectMember.project_id == doc.project_id,
        ProjectMember.user_id == user.id,
        ProjectMember.left_at.is_(None),
    ))).scalar_one_or_none()
    roles = ({member.role, *(member.extra_roles or [])} if member else set())
    senior = SENIOR_ROLES
    professional = PROFESSIONAL_ROLES
    if slot == SignoffSlot.CHIEF.value and not roles.intersection(senior):
        raise HTTPException(403, "总监签认须由本项目总监或总监代表操作")
    if slot == SignoffSlot.SUPERVISOR.value and not roles.intersection(professional):
        raise HTTPException(403, "专业签认须由本项目专业监理工程师或总监操作")
    if slot == SignoffSlot.REVIEWER.value:
        if not roles.intersection(professional):
            raise HTTPException(403, "复核须由本项目专业监理工程师或总监操作")
        signed = await current_signoffs(db, doc)
        if any(s.slot == SignoffSlot.INSPECTOR.value and s.signer_id == user.id for s in signed):
            raise HTTPException(403, "检查人与复核人不能是同一人")
    if slot in (SignoffSlot.INSPECTOR.value, SignoffSlot.ACCEPTOR.value) and not member:
        raise HTTPException(403, "签认人须是本项目在岗成员")
    permission = (
        "acceptance" if slot == SignoffSlot.ACCEPTOR.value or getattr(doc, "form_code", None) == "witness_record"
        else "station" if doc.doc_type == "旁站记录"
        else "inspection"
    )
    if slot in (SignoffSlot.INSPECTOR.value, SignoffSlot.ACCEPTOR.value) and not user.has_permission(permission):
        raise HTTPException(403, "当前项目岗位无权签认该类记录")
    if slot == SignoffSlot.PROJECT_SEAL.value and not user.has_permission("document_approve"):
        raise HTTPException(403, "项目用章需要文书签发权限")

