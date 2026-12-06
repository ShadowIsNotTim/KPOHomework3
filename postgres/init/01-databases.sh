#!/bin/bash
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<-EOSQL
    CREATE USER gateway WITH PASSWORD '${GATEWAY_DB_PASSWORD:-gateway}';
    CREATE DATABASE gateway_db OWNER gateway;

    CREATE USER file_service WITH PASSWORD '${FILE_DB_PASSWORD:-file_service}';
    CREATE DATABASE file_db OWNER file_service;

    CREATE USER analysis WITH PASSWORD '${ANALYSIS_DB_PASSWORD:-analysis}';
    CREATE DATABASE analysis_db OWNER analysis;
EOSQL

echo "Created gateway_db, file_db, analysis_db with dedicated owners."
