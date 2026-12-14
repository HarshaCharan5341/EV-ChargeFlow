from werkzeug.security import generate_password_hash

from chargeflow import create_app
from database import get_db


def _logged_in(app, username, password="long-test-password"):
    client = app.test_client()
    page = client.get("/login")
    token = page.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    response = client.post(
        "/login", data={"csrf_token": token, "username": username, "password": password}
    )
    assert response.status_code == 302
    return client


def test_imported_station_is_rendered_on_real_map(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test",
            "DATABASE": str(tmp_path / "india.sqlite3"),
        }
    )
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('map-user','map@example.test',?,'driver')",
            (generate_password_hash("long-test-password"),),
        )
        db.execute(
            "INSERT INTO map_stations(source_id,name,state,city,latitude,longitude,data_sources) VALUES('osm:1','Test charger','Telangana','Hyderabad',17.385,78.486,'OpenStreetMap')"
        )
    client = app.test_client()
    page = client.get("/login")
    token = page.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    assert (
        client.post(
            "/login",
            data={
                "csrf_token": token,
                "username": "map-user",
                "password": "long-test-password",
            },
        ).status_code
        == 302
    )
    response = client.get("/india-map?state=Telangana")
    assert response.status_code == 200
    assert (
        b"Test charger" in response.data
        and b'id="station-map"' in response.data
        and b"/india-map/stations" in response.data
    )
    assert (
        b"interactive OpenStreetMap" in response.data
        and b"Reservations are handled by each operator" in response.data
    )
    assert b"leaflet.markercluster" in response.data
    map_script = client.get("/static/js/india_map.js")
    assert (
        map_script.status_code == 200
        and b"OpenStreetMap contributors" in map_script.data
    )


def test_current_leaflet_map_loads_stations_through_viewport_api(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test",
            "DATABASE": str(tmp_path / "leaflet-viewport.sqlite3"),
        }
    )
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('leaflet-user','leaflet@example.test',?,'driver')",
            (generate_password_hash("long-test-password"),),
        )
        db.execute(
            "INSERT INTO map_stations(source_id,name,latitude,longitude,data_sources) "
            "VALUES('leaflet:1','Viewport charger',17.4,78.4,'test')"
        )

    client = _logged_in(app, "leaflet-user")
    page = client.get("/india-map")
    assert page.status_code == 200
    assert b'id="station-map-canvas"' in page.data
    assert b"leaflet@1.9.4/dist/leaflet.js" in page.data
    assert b"leaflet.markercluster@1.5.3/dist/leaflet.markercluster.js" in page.data
    assert b"/india-map/stations" in page.data

    script = client.get("/static/js/india_map.js")
    assert script.status_code == 200
    for interaction in (
        b"fetch(`${apiUrl}?${query}`",
        b"bounds.getWest()",
        b"bounds.getSouth()",
        b"bounds.getEast()",
        b"bounds.getNorth()",
        b'map.on("moveend", scheduleRefresh)',
        b"renderedMarkers.get(key)",
        b"markers.removeLayer(entry.marker)",
    ):
        assert interaction in script.data
    assert b"markers.clearLayers()" not in script.data

    result = client.get(
        "/india-map/stations",
        query_string={
            "west": 68,
            "south": 6,
            "east": 98,
            "north": 38,
            "zoom": 5,
        },
    )
    assert result.status_code == 200
    assert result.get_json()["stations"][0]["name"] == "Viewport charger"


def test_station_csv_export_neutralizes_spreadsheet_formulas(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test",
            "DATABASE": str(tmp_path / "csv.sqlite3"),
        }
    )
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('csv-user','csv@example.test',?,'driver')",
            (generate_password_hash("long-test-password"),),
        )
        db.execute(
            "INSERT INTO map_stations(source_id,name,state,latitude,longitude,data_sources) VALUES('csv:1','=HYPERLINK(\"https://bad.test\")','Telangana',17.4,78.4,'test')"
        )
    client = app.test_client()
    page = client.get("/login")
    token = page.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    client.post(
        "/login",
        data={
            "csrf_token": token,
            "username": "csv-user",
            "password": "long-test-password",
        },
    )
    response = client.get("/india-map/export.csv")
    assert response.status_code == 200
    assert b"'=HYPERLINK" in response.data


def test_station_correction_requires_admin_review(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test",
            "DATABASE": str(tmp_path / "review.sqlite3"),
        }
    )
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('reporter','reporter@example.test',?,'driver')",
            (generate_password_hash("long-test-password"),),
        )
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('reviewer','reviewer@example.test',?,'admin')",
            (generate_password_hash("long-test-password"),),
        )
        db.execute(
            "INSERT INTO map_stations(source_id,name,latitude,longitude,data_sources) VALUES('report:1','Review station',17.4,78.4,'test')"
        )
        station_id = db.execute(
            "SELECT id FROM map_stations WHERE source_id='report:1'"
        ).fetchone()[0]
    driver = app.test_client()
    page = driver.get("/login")
    token = page.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    driver.post(
        "/login",
        data={
            "csrf_token": token,
            "username": "reporter",
            "password": "long-test-password",
        },
    )
    detail = driver.get(f"/india-stations/{station_id}")
    token = detail.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    response = driver.post(
        f"/india-stations/{station_id}/report",
        data={
            "csrf_token": token,
            "connectors_text": "CCS2@100kW",
            "power_kw": "100",
            "address": "Updated address",
            "note": "Verified at the location",
        },
    )
    assert response.status_code == 302
    with app.app_context():
        assert (
            get_db().execute("SELECT status FROM station_reports").fetchone()[0]
            == "pending"
        )
        assert (
            get_db()
            .execute("SELECT max_power_kw FROM map_stations WHERE id=?", (station_id,))
            .fetchone()[0]
            is None
        )
    admin = app.test_client()
    page = admin.get("/login")
    token = page.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    admin.post(
        "/login",
        data={
            "csrf_token": token,
            "username": "reviewer",
            "password": "long-test-password",
        },
    )
    page = admin.get("/admin/station-reports")
    token = page.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    report_id = page.data.decode().split('name="report_id" value="')[1].split('"')[0]
    response = admin.post(
        "/admin/station-reports",
        data={"csrf_token": token, "report_id": report_id, "decision": "approved"},
    )
    assert response.status_code == 200 and b"report approved" in response.data
    with app.app_context():
        assert (
            get_db()
            .execute("SELECT max_power_kw FROM map_stations WHERE id=?", (station_id,))
            .fetchone()[0]
            == 100
        )


def test_station_favorite_add_remove_and_invalid_details(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test",
            "DATABASE": str(tmp_path / "favorites.sqlite3"),
        }
    )
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('favorite-user','favorite@example.test',?,'driver')",
            (generate_password_hash("long-test-password"),),
        )
        db.execute(
            "INSERT INTO map_stations(source_id,name,latitude,longitude,data_sources) VALUES('favorite:1','Favorite station',17.4,78.4,'test')"
        )
        station_id = db.execute(
            "SELECT id FROM map_stations WHERE source_id='favorite:1'"
        ).fetchone()[0]
    client = _logged_in(app, "favorite-user")
    assert client.get(f"/india-stations/{station_id}").status_code == 200
    assert client.get("/india-stations/99999").status_code == 404
    token = (
        client.get("/india-map")
        .data.decode()
        .split('name="csrf_token" value="')[1]
        .split('"')[0]
    )
    saved = client.post(
        f"/stations/{station_id}/favorite",
        data={"csrf_token": token},
        follow_redirects=True,
    )
    assert saved.status_code == 200 and b"Station saved to favorites" in saved.data
    assert b"Favorite station" in client.get("/favorites").data
    token = (
        client.get("/favorites")
        .data.decode()
        .split('name="csrf_token" value="')[1]
        .split('"')[0]
    )
    removed = client.post(
        f"/stations/{station_id}/favorite",
        data={"csrf_token": token},
        follow_redirects=True,
    )
    assert (
        removed.status_code == 200 and b"Station removed from favorites" in removed.data
    )
    assert b"No favorites yet" in client.get("/favorites").data
    with app.app_context():
        assert (
            get_db()
            .execute("SELECT COUNT(*) FROM station_favorites WHERE user_id=1")
            .fetchone()[0]
            == 0
        )
    assert (
        client.post("/stations/99999/favorite", data={"csrf_token": token}).status_code
        == 404
    )


def test_empty_station_map_and_filters_render_safely(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test",
            "DATABASE": str(tmp_path / "empty-map.sqlite3"),
        }
    )
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('empty-map','empty-map@example.test',?,'driver')",
            (generate_password_hash("long-test-password"),),
        )
    client = _logged_in(app, "empty-map")
    response = client.get("/india-map?page=garbage&min_power=bad")
    assert response.status_code == 200 and b"No stations match" in response.data


def test_viewport_station_endpoint_filters_and_validates_coordinates(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test",
            "DATABASE": str(tmp_path / "viewport.sqlite3"),
        }
    )
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('viewport-user','viewport@example.test',?,'driver')",
            (generate_password_hash("long-test-password"),),
        )
        db.executemany(
            "INSERT INTO map_stations(source_id,name,operator,state,city,district,address,latitude,longitude,connectors_text,max_power_kw,pricing,data_sources) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    "viewport:ccs",
                    "Hyderabad Fast Hub",
                    "Charge Co",
                    "Telangana",
                    "Hyderabad",
                    "Rangareddy",
                    "Main Road",
                    17.4,
                    78.4,
                    "CCS2",
                    100,
                    "Rs 12/kWh",
                    "test",
                ),
                (
                    "viewport:type2",
                    "Pune AC Point",
                    "Other Co",
                    "Maharashtra",
                    "Pune",
                    "Pune",
                    None,
                    18.5,
                    73.8,
                    "Type 2",
                    22,
                    None,
                    "test",
                ),
                (
                    "viewport:invalid",
                    "Invalid coordinate station",
                    "Bad Co",
                    "Telangana",
                    "Hyderabad",
                    None,
                    None,
                    95,
                    200,
                    "CCS",
                    100,
                    None,
                    "test",
                ),
            ],
        )
    client = _logged_in(app, "viewport-user")
    bounds = {
        "west": 68,
        "south": 6,
        "east": 98,
        "north": 38.5,
        "zoom": 5,
    }

    response = client.get(
        "/india-map/stations",
        query_string={
            **bounds,
            "q": "Hyderabad",
            "state": "Telangana",
            "connector": "CCS",
            "min_power": "50",
        },
    )
    assert response.status_code == 200
    result = response.get_json()
    assert result["total"] == 1
    assert result["stations"][0]["name"] == "Hyderabad Fast Hub"
    assert result["stations"][0]["pricing"] == "Rs 12/kWh"

    empty = client.get(
        "/india-map/stations",
        query_string={**bounds, "q": "No matching station"},
    ).get_json()
    assert empty == {"clustered": False, "stations": [], "total": 0}

    globally_bounded = client.get(
        "/india-map/stations",
        query_string={
            "west": -180,
            "south": -85,
            "east": 180,
            "north": 85,
            "zoom": 3,
        },
    ).get_json()
    assert {station["name"] for station in globally_bounded["stations"]} == {
        "Hyderabad Fast Hub",
        "Pune AC Point",
    }

    for invalid in (
        {**bounds, "west": "nan"},
        {**bounds, "east": 181},
        {**bounds, "south": 38.5},
        {**bounds, "zoom": 20},
        {**bounds, "min_power": "inf"},
    ):
        assert (
            client.get("/india-map/stations", query_string=invalid).status_code == 400
        )

    anonymous = app.test_client().get(
        "/india-map/stations", query_string=bounds
    )
    assert anonymous.status_code == 302 and "/login" in anonymous.location


def test_viewport_endpoint_aggregates_large_results_without_dropping_stations(
    tmp_path,
):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test",
            "DATABASE": str(tmp_path / "viewport-large.sqlite3"),
        }
    )
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('large-map-user','large-map@example.test',?,'driver')",
            (generate_password_hash("long-test-password"),),
        )
        db.executemany(
            "INSERT INTO map_stations(source_id,name,state,latitude,longitude,data_sources) VALUES(?,?,?,?,?,?)",
            [
                (f"large:{i}", f"Station {i}", "Telangana", 17.4, 78.4, "test")
                for i in range(2501)
            ],
        )
    result = _logged_in(app, "large-map-user").get(
        "/india-map/stations",
        query_string={
            "west": 68,
            "south": 6,
            "east": 98,
            "north": 38.5,
            "zoom": 5,
        },
    ).get_json()
    assert result["total"] == 2501
    assert result["clustered"] is True
    assert len(result["stations"]) < 2501
    assert sum(cluster["cluster_count"] for cluster in result["stations"]) == 2501
