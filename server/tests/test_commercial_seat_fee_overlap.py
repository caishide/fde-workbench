"""同一人、不同收款的席位费互斥。用真实双连接验证提交顺序。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from queue import Queue
from time import monotonic, sleep

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from conftest import INITIAL_PASSWORD, seed_seat_fee_ledger_row
from fde_api.auth.models import User
from fde_api.commercial.billing_service import charge_first_order_seat_fee
from fde_api.commercial.ledger_service import record_revenue_entry, void_revenue_entry
from fde_api.commercial.models import CommercialEntitlement, CommercialRevenueLedger
from fde_api.commercial.service import CommercialServiceError, activate_seat
from fde_api.dispatch.admission_service import AdmissionServiceError, activate_from_first_delivery
from fde_api.dispatch.models import DelivererAdmission
from test_commercial_revenue_ledger import _delivery_chain, _ledger_admin_url
from test_deliverer_admissions import _admin, _elect_first_fee, _make_user, _provisional
from test_research_subjects_api import admin_client, authorized_client_factory  # noqa: F401


def _seat_rows(session, user_id):
    return list(session.scalars(select(CommercialRevenueLedger).where(
        CommercialRevenueLedger.subject_user_id == user_id,
        CommercialRevenueLedger.subject_type == "seat_fee",
        CommercialRevenueLedger.status != "voided",
    )))


def _purchase(session, actor, user_id, payment_id, **fields):
    return record_revenue_entry(
        session, actor=actor, subject_type="seat_fee", line_item="software_subscription",
        subject_user_id=user_id, payment_id=payment_id, confirm_password=INITIAL_PASSWORD, **fields,
    )


@pytest.fixture(params=["provisional", "regular"])
def applicant(request, db_session):
    admin = _admin(db_session)
    if request.param == "regular":
        yield admin, _make_user(db_session, role="fde_engineer"), None
        return
    user = _make_user(db_session)
    admission_id = _provisional(db_session, admin, user)
    yield admin, user, admission_id
    # 已提交的转正申请须先于项目清理，否则 ON DELETE SET NULL 违反转正约束。
    db_session.rollback()
    db_session.delete(db_session.get(DelivererAdmission, admission_id))
    db_session.commit()


@pytest.mark.parametrize("first", ["activation", "bundle"])
@pytest.mark.parametrize("commit", [True, False])
def test_activation_and_manual_bundle_serialize(app, db_session, applicant, first, commit):
    admin, user, admission_id = applicant
    project, package, payment, _ = _delivery_chain(db_session, user)
    package_id = package.id
    project.status = "completed"
    _elect_first_fee(db_session, user)
    _, _, other, _ = _delivery_chain(db_session, user)
    admin_id, user_id, project_id = admin.id, user.id, project.id
    payment_id, other_id = payment.id, other.id
    assert payment_id != other_id
    engine = db_session.get_bind()
    ready = Queue()

    def write(session, kind):
        actor = session.get(User, admin_id)
        if kind == "bundle":
            # 普通首单还共享同一交付包，覆盖外键与权益锁的先后次序。
            _purchase(
                session, actor, user_id, other_id, package_code="bootcamp_practical",
                delivery_package_id=package_id if admission_id is None else None,
            )
        elif admission_id is not None:
            activate_from_first_delivery(
                session, actor=actor, admission_id=admission_id, project_id=project_id,
                confirm_password=INITIAL_PASSWORD,
            )
        else:
            charge_first_order_seat_fee(
                session, actor=actor, user_id=user_id, package_id=package_id,
                confirm_password=INITIAL_PASSWORD,
            )

    def compete():
        with app.app_context(), Session(engine) as session:
            session.execute(text("SET LOCAL lock_timeout = '15s'"))
            ready.put(session.scalar(text("SELECT pg_backend_pid()")))
            try:
                write(session, "bundle" if first == "activation" else "activation")
                session.commit()
            except (CommercialServiceError, AdmissionServiceError) as error:
                session.rollback()
                return error.status, error.code
            return 200, None

    write(db_session, first)
    db_session.flush()
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(compete)
        try:
            pid = ready.get(timeout=10)
            deadline = monotonic() + 10
            # 等到确实阻塞在本事务上再提交，不用固定延时推测写入顺序。
            while not result.done() and not db_session.scalar(
                text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))"), {"pid": pid}
            ):
                assert monotonic() < deadline, "第二笔未到达锁点"
                sleep(0.01)
            if result.done():
                pytest.fail(f"第二笔未等待第一笔事务结束，返回 {result.result()}")
            if commit:
                db_session.commit()
            else:
                db_session.rollback()
        except BaseException:
            db_session.rollback()
            raise
        status, code = result.result(timeout=15)

    db_session.expire_all()
    activated = (first == "activation") == commit
    assert [row.payment_id for row in _seat_rows(db_session, user_id)] == [
        payment_id if activated else other_id
    ]
    if commit:
        assert status == 409
        assert code == ("seat_already_active" if activated else "seat_fee_already_included")
    else:
        assert status == 200
    if admission_id is not None:
        admission = db_session.get(DelivererAdmission, admission_id)
        assert admission.status == ("activated" if activated else "provisional")
        assert admission.first_delivery_project_id == (project_id if activated else None)
    seat = db_session.get(CommercialEntitlement, user_id)
    assert seat.seat_status == ("active" if activated else "none")


@pytest.mark.parametrize("source", ["first_delivery", "bootcamp_practical"])
def test_unactivated_fee_blocks_another_bundle(db_session, source):
    admin, user = _admin(db_session), _make_user(db_session)
    _, _, payment, _ = _delivery_chain(db_session, user)
    existing = seed_seat_fee_ledger_row(
        db_session, user.id, package_code=source, status="reconciled",
    )
    with pytest.raises(CommercialServiceError) as denied:
        _purchase(db_session, admin, user.id, payment.id, seat_source="bootcamp_mentorship")
    assert (denied.value.status, denied.value.code) == (409, "seat_fee_already_charged")
    assert _seat_rows(db_session, user.id) == [existing]


def test_expired_seat_can_renew_once(db_session):
    admin, user = _admin(db_session), _make_user(db_session)
    _, _, payment, _ = _delivery_chain(db_session, user)
    _, _, other, _ = _delivery_chain(db_session, user)
    old = datetime.now(timezone.utc) - timedelta(days=395)
    prior = seed_seat_fee_ledger_row(
        db_session, user.id, package_code="first_delivery", occurred_at=old,
    )
    db_session.add(CommercialEntitlement(
        user_id=user.id, seat_status="active", seat_source="first_delivery",
        seat_activated_at=old, seat_expires_at=old + timedelta(days=365),
    ))
    db_session.commit()
    renewal = _purchase(db_session, admin, user.id, payment.id, package_code="bootcamp_practical")
    db_session.commit()
    with pytest.raises(CommercialServiceError) as denied:
        _purchase(db_session, admin, user.id, other.id, package_code="bootcamp_mentorship")
    assert denied.value.status == 409
    assert {row.id for row in _seat_rows(db_session, user.id)} == {prior.id, renewal["entry"]["id"]}


@pytest.mark.parametrize("first", ["manual", "order"])
def test_named_subscription_without_package_cannot_duplicate_first_order(db_session, first):
    admin, user = _admin(db_session), _make_user(db_session, role="fde_engineer")
    _, package, _, _ = _delivery_chain(db_session, user)
    _, _, other, _ = _delivery_chain(db_session, user)
    _elect_first_fee(db_session, user)

    def charge(kind):
        if kind == "manual":
            _purchase(db_session, admin, user.id, other.id)
        else:
            charge_first_order_seat_fee(
                db_session, actor=admin, user_id=user.id, package_id=package.id,
                confirm_password=INITIAL_PASSWORD,
            )

    charge(first)
    db_session.commit()
    with pytest.raises(CommercialServiceError) as denied:
        charge("order" if first == "manual" else "manual")
    assert denied.value.status == 409
    assert len(_seat_rows(db_session, user.id)) == 1


def test_void_then_correct_and_keep_non_seat_items_independent(db_session):
    admin, user = _admin(db_session), _make_user(db_session)
    _, _, payment, _ = _delivery_chain(db_session, user)
    prior = seed_seat_fee_ledger_row(db_session, user.id)
    void_revenue_entry(
        db_session, actor=admin, entry_id=prior.id, reason="更正", confirm_password=INITIAL_PASSWORD,
    )
    db_session.commit()
    for item in ("enterprise_subscription", "usage"):
        record_revenue_entry(
            db_session, actor=admin, subject_user_id=user.id, subject_type="seat_fee",
            line_item=item, payment_id=payment.id, confirm_password=INITIAL_PASSWORD,
        )
    correction = _purchase(
        db_session, admin, user.id, payment.id, package_code="bootcamp_mentorship",
        reversal_of_id=prior.id,
    )
    assert correction["entry"]["reversal_of_id"] == prior.id
    assert {row.line_item for row in _seat_rows(db_session, user.id)} == {
        "enterprise_subscription", "usage", "software_subscription",
    }


def test_manual_bundle_http_requires_subject_and_checks_overlap(db_session, admin_client):
    user = _make_user(db_session)
    _, _, payment, _ = _delivery_chain(db_session, user)
    payload = {
        "subject_type": "seat_fee", "line_item": "software_subscription",
        "payment_id": payment.id, "confirm_password": INITIAL_PASSWORD,
    }
    url = _ledger_admin_url()
    seed_seat_fee_ledger_row(db_session, user.id, package_code="first_delivery")
    db_session.commit()
    for fields, status, code in (
        ({"package_code": "bootcamp_practical"}, 400, "invalid_request"),
        ({"seat_source": "bootcamp_mentorship"}, 400, "invalid_request"),
        ({"package_code": "unknown"}, 400, "invalid_package_code"),
        ({"package_code": "bootcamp_practical", "seat_source": "bootcamp_mentorship",
          "subject_user_id": user.id}, 400, "invalid_seat_source"),
        ({"package_code": ["bootcamp_practical"]}, 400, "invalid_package_code"),
        ({"seat_source": ["bootcamp_practical"]}, 400, "invalid_seat_source"),
        ({"subject_user_id": user.id, "seat_source": "bootcamp_practical"}, 409, "seat_fee_already_charged"),
        ({"subject_user_id": user.id, "package_code": "first_delivery"}, 409, "first_order_fee_requires_charge_path"),
    ):
        response = admin_client.post(url, json={**payload, **fields})
        assert response.status_code == status
        assert response.json["error"]["code"] == code
    assert len(_seat_rows(db_session, user.id)) == 1
    assert db_session.get(CommercialEntitlement, user.id) is None


def test_active_bundle_only_accepts_its_own_voided_correction_once(db_session):
    admin, user, other = _admin(db_session), _make_user(db_session), _make_user(db_session)
    _, _, payment, _ = _delivery_chain(db_session, user)
    _, _, replacement, _ = _delivery_chain(db_session, user)
    _, _, repeat, _ = _delivery_chain(db_session, user)
    source = "bootcamp_practical"
    prior = _purchase(db_session, admin, user.id, payment.id, package_code=source)["entry"]
    activate_seat(
        db_session, actor=admin, user_id=user.id, seat_source=source,
        expires_at=(datetime.now(timezone.utc) + timedelta(days=365)).isoformat(),
        confirm_password=INITIAL_PASSWORD,
    )
    unrelated = seed_seat_fee_ledger_row(db_session, other.id)
    stale = seed_seat_fee_ledger_row(
        db_session, user.id, occurred_at=datetime.now(timezone.utc) - timedelta(days=395),
    )
    for entry_id in (prior["id"], unrelated.id, stale.id):
        void_revenue_entry(
            db_session, actor=admin, entry_id=entry_id, reason="更正", confirm_password=INITIAL_PASSWORD,
        )
    db_session.commit()
    for original, code in ((unrelated.id, source), (stale.id, source), (prior["id"], "bootcamp_mentorship")):
        with pytest.raises(CommercialServiceError) as denied:
            _purchase(db_session, admin, user.id, replacement.id, package_code=code, reversal_of_id=original)
        assert denied.value.status == 409
    corrected = _purchase(
        db_session, admin, user.id, replacement.id, package_code=source, reversal_of_id=prior["id"],
    )["entry"]
    db_session.commit()
    assert corrected["occurred_at"] == prior["occurred_at"]
    with pytest.raises(CommercialServiceError) as denied:
        _purchase(db_session, admin, user.id, repeat.id, package_code=source, reversal_of_id=prior["id"])
    assert denied.value.status == 409
    assert [row.id for row in _seat_rows(db_session, user.id)] == [corrected["id"]]
