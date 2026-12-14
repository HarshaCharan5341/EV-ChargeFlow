FROM python:3.13-slim AS cpp-builder

RUN apt-get update \
    && apt-get install -y --no-install-recommends g++ \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY cpp_engine/ ./cpp_engine/
RUN mkdir -p /out \
    && g++ -std=c++17 -O2 -Wall -Wextra -Wpedantic \
       -I cpp_engine/include \
       cpp_engine/src/main.cpp \
       cpp_engine/src/dijkstra.cpp \
       cpp_engine/src/astar.cpp \
       cpp_engine/src/scheduler.cpp \
       cpp_engine/src/min_cost_flow.cpp \
       cpp_engine/src/energy_optimizer.cpp \
       cpp_engine/src/recommender.cpp \
       -o /out/chargeflow_engine

FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CHARGEFLOW_DATABASE=/app/database/chargeflow.sqlite3 \
    CHARGEFLOW_ENGINE=/usr/local/bin/chargeflow_engine

RUN apt-get update \
    && apt-get install -y --no-install-recommends libstdc++6 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY . ./
COPY --from=cpp-builder /out/chargeflow_engine /usr/local/bin/chargeflow_engine

RUN python scripts/import_india_stations.py --reset \
    && python scripts/seed_database.py \
    && python -c "import sqlite3; db=sqlite3.connect('/app/database/chargeflow.sqlite3'); result=db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone(); assert result[0] == 0; db.close()" \
    && rm -f /app/database/chargeflow.sqlite3-wal /app/database/chargeflow.sqlite3-shm \
    && printf '%s\n' '{"algorithm":"dijkstra","source":0,"destination":1,"nodes":[{"id":0,"x":0,"y":0},{"id":1,"x":1,"y":0}],"edges":[{"from":0,"to":1,"weight":1}]}' \
       | /usr/local/bin/chargeflow_engine \
       | python -c 'import json,sys; result=json.load(sys.stdin); assert result.get("success") is True and result.get("distance") == 1'

EXPOSE 10000
CMD ["sh", "scripts/start_render.sh"]
