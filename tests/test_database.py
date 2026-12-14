import sqlite3

import pytest
from werkzeug.security import generate_password_hash

from chargeflow import create_app
from database import get_db, transaction


@pytest.fixture
def booking_db(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "db-test",
            "DATABASE": str(tmp_path / "booking.sqlite3"),
        }
    )
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('driver','driver@example.test',?,'driver')",
            (generate_password_hash("long-password"),),
        )
        db.execute("INSERT INTO road_nodes(id,x,y) VALUES(1,0,0)")
        db.execute(
            "INSERT INTO stations(id,name,location,node_id,x,y,power_kw,price_kwh,connectors) VALUES(1,'station','area',1,0,0,50,10,'CCS')"
        )
        db.execute(
            "INSERT INTO charging_ports(id,station_id,port_number,power_kw,connector) VALUES(1,1,1,50,'CCS'),(2,1,2,50,'CCS')"
        )
        db.execute(
            "INSERT INTO vehicles(id,owner_id,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector) VALUES(1,1,'test',60,20,80,50,'CCS')"
        )
        yield db


def add_booking(db, port_id, start, end, status="confirmed"):
    return db.execute(
        "INSERT INTO bookings(user_id,vehicle_id,station_id,port_id,start_utc,end_utc,energy_kwh,cost,status) VALUES(1,1,1,?,?,?,10,100,?)",
        (port_id, start, end, status),
    )


def test_booking_trigger_rejects_overlapping_intervals_and_transaction_rolls_back(
    booking_db,
):
    db = booking_db
    with transaction(db):
        add_booking(db, 1, "2030-01-01T10:00:00+00:00", "2030-01-01T11:00:00+00:00")
    with pytest.raises(sqlite3.IntegrityError, match="overlapping booking"):
        with transaction(db):
            add_booking(db, 1, "2030-01-01T10:30:00+00:00", "2030-01-01T11:30:00+00:00")
    assert db.execute("SELECT COUNT(*) FROM bookings").fetchone()[0] == 1


def test_booking_trigger_allows_adjacent_intervals_and_other_ports(booking_db):
    db = booking_db
    add_booking(db, 1, "2030-01-01T10:00:00+00:00", "2030-01-01T11:00:00+00:00")
    add_booking(db, 1, "2030-01-01T11:00:00+00:00", "2030-01-01T12:00:00+00:00")
    add_booking(db, 2, "2030-01-01T10:30:00+00:00", "2030-01-01T11:30:00+00:00")
    assert db.execute("SELECT COUNT(*) FROM bookings").fetchone()[0] == 3


def test_booking_trigger_compares_timestamp_offsets_as_instants(booking_db):
    db = booking_db
    add_booking(db, 1, "2030-01-01T10:00:00+00:00", "2030-01-01T11:00:00+00:00")
    with pytest.raises(sqlite3.IntegrityError, match="overlapping booking"):
        add_booking(db, 1, "2030-01-01T15:30:00+05:30", "2030-01-01T16:30:00+05:30")


def test_booking_update_cannot_move_reservation_into_conflict(booking_db):
    db = booking_db
    first = add_booking(
        db, 1, "2030-01-01T10:00:00+00:00", "2030-01-01T11:00:00+00:00"
    ).lastrowid
    second = add_booking(
        db, 2, "2030-01-01T11:00:00+00:00", "2030-01-01T12:00:00+00:00"
    ).lastrowid
    with pytest.raises(sqlite3.IntegrityError, match="overlapping booking"):
        db.execute(
            "UPDATE bookings SET port_id=1,start_utc='2030-01-01T10:30:00+00:00',end_utc='2030-01-01T11:30:00+00:00' WHERE id=?",
            (second,),
        )
    assert (
        db.execute("SELECT port_id FROM bookings WHERE id=?", (first,)).fetchone()[0]
        == 1
    )
    assert (
        db.execute("SELECT port_id FROM bookings WHERE id=?", (second,)).fetchone()[0]
        == 2
    )


def test_cancelled_booking_does_not_block_a_new_reservation(booking_db):
    db = booking_db
    add_booking(
        db, 1, "2030-01-01T10:00:00+00:00", "2030-01-01T11:00:00+00:00", "cancelled"
    )
    add_booking(
        db, 1, "2030-01-01T10:00:00+00:00", "2030-01-01T11:00:00+00:00", "confirmed"
    )
    assert db.execute("SELECT COUNT(*) FROM bookings").fetchone()[0] == 2


def test_foreign_keys_reject_unknown_booking_port(booking_db):
    with pytest.raises(sqlite3.IntegrityError):
        add_booking(
            booking_db, 999, "2030-01-01T10:00:00+00:00", "2030-01-01T11:00:00+00:00"
        )


def test_database_check_constraints_and_integrity_report(booking_db):
    db = booking_db
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO bookings(user_id,vehicle_id,station_id,port_id,start_utc,end_utc,energy_kwh,cost,status) VALUES(1,1,1,1,'2030-01-01T10:00:00+00:00','2030-01-01T11:00:00+00:00',0,100,'confirmed')"
        )
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_existing_users_receive_active_status_without_losing_records(tmp_path):
    database = tmp_path / "legacy-users.sqlite3"
    password_hash = generate_password_hash("legacy-password")
    legacy = sqlite3.connect(database)
    legacy.execute(
        "CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, "
        "email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, "
        "role TEXT NOT NULL CHECK(role IN ('driver','admin')), "
        "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    legacy.execute(
        "INSERT INTO users(id,username,email,password_hash,role,created_at) "
        "VALUES(7,'legacy-user','legacy@example.test',?,'driver','2020-01-02 03:04:05')",
        (password_hash,),
    )
    legacy.commit()
    legacy.close()

    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "migration-test",
            "DATABASE": str(database),
        }
    )
    with app.app_context():
        db = get_db()
        account = db.execute(
            "SELECT id,username,email,password_hash,role,created_at,is_active "
            "FROM users WHERE id=7"
        ).fetchone()
        assert tuple(account) == (
            7,
            "legacy-user",
            "legacy@example.test",
            password_hash,
            "driver",
            "2020-01-02 03:04:05",
            1,
        )
        db.execute("UPDATE users SET is_active=0 WHERE id=7")

    restarted_app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "migration-test",
            "DATABASE": str(database),
        }
    )
    with restarted_app.app_context():
        account = (
            get_db()
            .execute("SELECT id,password_hash,is_active FROM users WHERE id=7")
            .fetchone()
        )
        assert tuple(account) == (7, password_hash, 0)
