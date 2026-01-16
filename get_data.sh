#!/bin/bash

# Database connection settings
HOST="192.168.2.149"
PORT="5433"
USER="postgres"
DBNAME="vedas_dataset_catalog"
PASSWORD="Vedas@123"

# --- DEFAULTS ---
TABLE=""
COLUMNS="*"
PATTERN=""
PATTERN_COLUMN=""
LIMIT=""
ORDER_BY=""
ORDER=""
DISTINCT=false
SHOW_COLUMNS=false
SHOW_TABLES=false
SHOW_SCHEMA=false
WHERE=""
VERBOSE=false

# --- HELP ---
usage() {
  echo "Usage: $0 [options]"
  echo
  echo "Options:"
  echo "  --table <table>               Table to select from (REQUIRED for data queries)"
  echo "  --show-tables                 List tables in the current database"
  echo "  --show-columns                List columns for --table"
  echo "  --show-schema                 Show table schema for --table"
  echo "  --columns <col1,col2,...>     Columns to display (default: all)"
  echo "  --pattern <string>            Pattern to search for (ILIKE, default column: first in --columns or table PK)"
  echo "  --pattern-column <col>        Column for pattern search"
  echo "  --where <SQL>                 Custom WHERE clause (overrides --pattern)"
  echo "  --limit <N>                   Limit the result count"
  echo "  --order-by <col>              Order by column"
  echo "  --desc                        Descending order"
  echo "  --asc                         Ascending order"
  echo "  --distinct                    Show only distinct rows"
  echo "  --verbose                     Print full SQL query"
  echo "  -h, --help                    Show this help"
  exit 1
}

# --- PARSE OPTIONS ---
while [[ $# -gt 0 ]]; do
  case "$1" in
    --table)         TABLE="$2"; shift 2 ;;
    --show-tables)   SHOW_TABLES=true; shift ;;
    --show-columns)  SHOW_COLUMNS=true; shift ;;
    --show-schema)   SHOW_SCHEMA=true; shift ;;
    --columns)       COLUMNS="$2"; shift 2 ;;
    --pattern)       PATTERN="$2"; shift 2 ;;
    --pattern-column) PATTERN_COLUMN="$2"; shift 2 ;;
    --limit)         LIMIT="$2"; shift 2 ;;
    --order-by)      ORDER_BY="$2"; shift 2 ;;
    --desc)          ORDER="DESC"; shift ;;
    --asc)           ORDER="ASC"; shift ;;
    --distinct)      DISTINCT=true; shift ;;
    --where)         WHERE="$2"; shift 2 ;;
    --verbose)       VERBOSE=true; shift ;;
    -h|--help)       usage ;;
    *) echo "Unknown option: $1"; usage ;;
  esac
done

# --- SHOW TABLES ---
if [ "$SHOW_TABLES" = true ]; then
  echo "Listing tables in your database:"
  PGPASSWORD=$PASSWORD psql -h $HOST -p $PORT -U $USER -d $DBNAME -c "\dt"
  exit 0
fi

# --- SHOW COLUMNS ---
if [ "$SHOW_COLUMNS" = true ]; then
  if [ -z "$TABLE" ]; then
    echo "Error: --table is required for --show-columns."
    usage
  fi
  echo "Listing columns for table '$TABLE':"
  PGPASSWORD=$PASSWORD psql -h $HOST -p $PORT -U $USER -d $DBNAME -c "\d+ $TABLE"
  exit 0
fi

# --- SHOW SCHEMA ---
if [ "$SHOW_SCHEMA" = true ]; then
  if [ -z "$TABLE" ]; then
    echo "Error: --table is required for --show-schema."
    usage
  fi
  echo "Schema for table '$TABLE':"
  PGPASSWORD=$PASSWORD psql -h $HOST -p $PORT -U $USER -d $DBNAME -c "\dt+ $TABLE"
  exit 0
fi

# Only require --table for data queries (not for show-tables/-columns/-schema)
if [ -z "$TABLE" ]; then
  echo "Error: --table is required for data queries."
  usage
fi

# --- BUILD WHERE CLAUSE ---
if [ -n "$WHERE" ]; then
  WHERE_CLAUSE="WHERE $WHERE"
elif [ -n "$PATTERN" ]; then
  SEARCH_COLUMN="$PATTERN_COLUMN"
  if [ -z "$SEARCH_COLUMN" ]; then
    # Default to first in --columns or id
    SEARCH_COLUMN=$(echo "$COLUMNS" | cut -d, -f1)
    [ "$SEARCH_COLUMN" = "*" ] && SEARCH_COLUMN="id"
  fi
  WHERE_CLAUSE="WHERE $SEARCH_COLUMN ILIKE '%$PATTERN%'"
else
  WHERE_CLAUSE=""
fi

# --- DISTINCT ---
if $DISTINCT; then
  SELECT_CLAUSE="SELECT DISTINCT $COLUMNS"
else
  SELECT_CLAUSE="SELECT $COLUMNS"
fi

# --- ORDER BY ---
ORDER_BY_CLAUSE=""
if [ -n "$ORDER_BY" ]; then
  ORDER_BY_CLAUSE="ORDER BY $ORDER_BY"
  if [ -n "$ORDER" ]; then
    ORDER_BY_CLAUSE+=" $ORDER"
  fi
fi

# --- LIMIT ---
LIMIT_CLAUSE=""
if [ -n "$LIMIT" ]; then
  LIMIT_CLAUSE="LIMIT $LIMIT"
fi

# --- FINAL QUERY ---
query="SELECT data_id FROM published_rasters WHERE dataset_id = 'T6S1P12' AND ST_Intersects(bounds, ST_MakeEnvelope($x1, $y1, $x2, $y2, 4326));"
SQL="$SELECT_CLAUSE FROM $TABLE $WHERE_CLAUSE $ORDER_BY_CLAUSE $LIMIT_CLAUSE;"

if $VERBOSE; then
  echo "SQL Query: $SQL"
fi

PGPASSWORD=$PASSWORD psql -h $HOST -p $PORT -U $USER -d $DBNAME -c "$SQL"
