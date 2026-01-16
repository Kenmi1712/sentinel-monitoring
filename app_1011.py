import os
import glob
import json
import re
import subprocess
import threading
from datetime import datetime
from flask import Flask, render_template, jsonify, request
import pandas as pd
import geopandas as gpd
import numpy as np

app = Flask(__name__)

# Paths configuration
EXCEL_PATH_S2 = '/mnt/vol1_159/download_file_monitor/copernicus'
EXCEL_PATH_AWIFS = '/mnt/vol1_159/download_file_monitor/bhoonidhi/awifs'
SHAPEFILE_PATH = '/home/sac/Documents/monitoring_sentinel/data/india_shapefile/india_shapefile.shp'
FASTDB_PATH = 'data/fastdb'
SCRIPT_PATH = '/home/sac/Documents/db_scripts/get_data.sh'

SATELLITE_PATHS = {
    'SENTINEL-1': EXCEL_PATH_S2,
    'SENTINEL-2': EXCEL_PATH_S2,
    'AWIFS': EXCEL_PATH_AWIFS,
}

PROCESSED_PATHS = {
    'MSI' : '/mnt/115_data/T0/T0S1/T0S1P0',
    'NDVI': '/mnt/115_data/T3/T3S1/T3S1P1'
}

PRODUCT_COLUMNS = {
    'SENTINEL-1': ['Id', 'Name', 'ContentLength', 'ContentDate_Start', 'Download_Status',
                   'Download_Time', 'Download_Speed', 'Download_Date', 'Error_Message'],
    'SENTINEL-2': ['Id', 'Name', 'ContentLength', 'ContentDate_Start', 'Download_Status',
                   'Download_Time', 'Download_Speed', 'Download_Date', 'MSI_L2B_Processed', 'MSI_L2A_DB','NDVI_Processed', 'NDVI_DB',
                   'Error_Message'],
    'AWIFS': ['id', 'collection', 'satellite', 'sensor', 'datetime', 'online',
              'itemStatus', 'coverage', 'isPartial', 'downloadstatus'],
}

cache = {
    # 'MSI_RAW': set(),
    # 'NDVI_RAW': set(),
    'MSI': set(),       # normalized sets for matching
    'NDVI': set(),
    'updating': False,
    'last_updated': None,
}

processed_files_cache = {
    'MSI': set(),
    'NDVI' : set(),
    'last_updated':None
}

# ===== Shell Script Integration =====
def run_shell_query(dataset_id, output_file):
    try:
        os.makedirs(FASTDB_PATH, exist_ok=True)
        cmd = [
            'bash', SCRIPT_PATH,
            '--table', 'published_rasters',
            '--columns', 'data_id,dataset_id',
            '--where', f"dataset_id = '{dataset_id}'",
            '--order-by', 'timestamp',
            '--desc'
        ]
        print(f"Running: {' '.join(cmd)}")
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode == 0:
            output_path = os.path.join(FASTDB_PATH, output_file)
            with open(output_path, 'w') as f:
                f.write(result.stdout)
            print(f"✓ Created {output_file}")
            return True
        else:
            print(f"✗ Shell script error ({dataset_id}): {result.stderr}")
            return False
    except Exception as e:
        print(f"✗ Exception for {dataset_id}: {e}")
        return False

def update_cache_files():
    if cache['updating']:
        print("Cache update already in progress, skipping...")
        return
    cache['updating'] = True
    print("=" * 60)
    print("Starting FastDB cache update...")
    print("=" * 60)
    try:
        success_msi = run_shell_query('T0S1P0', 'T0S1P0.txt')
        success_ndvi = run_shell_query('T3S1P1', 'T3S1P1.txt')
        if success_msi and success_ndvi:
            print("✓ Fastdb cache updated successfully")
            load_cache()
            cache['last_updated'] = datetime.now()
        else:
            print("✗ Fastdb cache update completed with errors")
    except Exception as e:
        print(f"✗ Error during cache update: {e}")
    finally:
        cache['updating'] = False
        print("=" * 60)

def scan_processed_files(base_path):
    file_set = set()

    print(f"Scanning Path is {base_path}")

    if not os.path.exists(base_path):
        print(f"Warning : Path does not exist: {base_path}")
        return file_set
    print(f"Path exist {base_path}")
    
    try:
        result = subprocess.run(
            ['find', base_path, '-type', '-f', '-name', '*.tif'],
            capture_output=True,
            text=True,
            timeout=30
        )

        if result.returncode == 0:
            tif_files = result.stdout.strip().split('\n')
            for file_path in tif_files:
                if not file_path:
                    continue
                filename = os.path.basename(filepath)

                tile_id, date_str = extract_tile_id(filename)
                if tile_id and date_str:
                    file_set.add((tile_id, date_str))

        print(f"Found {len(file_set)} unique tile+date .tif files in {base_path}")
        return file_set
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"Error scanning {base_path}: {e}")
        return file_set

def load_processed_files_cache():
    print("=" * 60)
    print("Scaning Processed files")
    print("=" * 60)

    processed_files_cache['MSI'] = scan_processed_files(PROCESSED_PATHS['MSI'])
    processed_files_cache['NDVI'] = scan_processed_files(PROCESSED_PATHS['NDVI'])
    processed_files_cache['last_updated'] = datetime.now

    print(f"MSI Processed files = {len(processed_files_cache['MSI'])} and NDVI Processed files = {len(processed_files_cache['NDVI'])}")

    if processed_files_cache['MSI']:
        samples = list(processed_files_cache['MSI'])[:5]
        print(f"Sample MSI : {samples}")

    print("=" * 60)


def get_processed_files_sets():
    return processed_files_cache['MSI'], processed_files_cache['NDVI']


def check_processed_file_exists(name, file_set):
    if not name or not file_set:
        return False
    
    tile_id, date_str = extract_tile_id(name)
    if not tile_id or not date_str:
        return False
    matched = (tile_id, date_str) in file_set

    if matched:
        print(f"Processed File exists: tile={tile_id}, date = {date_str}")
    return matched

def updated_processed_files_background():
    thread = threading.Thread(target=load_processed_files_cache, daemon=True)
    thread.start()


# Normalize filenames: truncate at '.SAFE', remove T in datetimes, lowercase
def normalize_filename(name):
    if not name:
        return ''
    # base = name.split('.SAFE')[0]
    # # Replace date-time with removed 'T'
    # # base = re.sub(r'(\d{8})T(\d{6})', r'\1\2', base)
    # print("baseee is ", base)
    # if base=='':
    #     return ''
    # print("baseee is ", base)
    # base_t = base.split("_")[2]
    # print("baseee tttttt is ", base_t)

    # if "T" not in base_t:

    #     base_t = base_t[:5]+"T"+base_t[6:]
    # base_parts=base.split("_")
    # base_parts[2]=base_t
    # base="_".join(base_parts)
    
    parts = name.split('.SAFE')
    base = parts[0]
    return base.lower().strip()

def normalize_cache_name(name, dataset_id):
    if not name:
        return ''

    parts = name.split('.SAFE')
    base = parts[0]

    if dataset_id == 'T0S1P0':
        def insert_t(match):
            return f"{match.grout(1)}T{match.group(2)}"
        base = re.sub(r'(\d{8})(\d{6})', insert_t, base)
    return base.lower().strip()


def extract_tile_id(name):
    if not name:
        return None, None

    # match = re.search(r'[tT](\d{2}[a-zA-Z]{3})', name, re.IGNORECASE)
    tile_match = re.search(r'[tT](\d{2}[a-zA-Z]{3})', name, re.IGNORECASE)
    tile_id = tile_match.group(1).lower() if tile_match else None

    date_match = re.search(r'(\d{8})', name)
    date_str = date_match.group(1) if date_match else None

    # if match:
    #     return match.group(1).lower()
    return tile_id, date_str

def load_cache():
    def load_tile_set(filename):
        tiles = set()
        path = os.path.join(FASTDB_PATH, filename)
        if not os.path.exists(path):
            print(f"Warning: {path} not found")
            return tiles
        with open(path, 'r') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('---') or 'data_id' in line.lower() or line.startswith('('):
                    continue
                if '|' not in line:
                    continue
                parts = line.split('|')
                if len(parts) < 1:
                    continue
                data_id = parts[0].strip()
                if data_id and not data_id.startswith('-'):
                    tile_id, date_str = extract_tile_id(data_id)
                    if tile_id and date_str:
                        tiles.add((tile_id, date_str))
                    # raw_set.add(data_id)
        print(f"Loaded {len(tiles)} entries from {filename}")
        return tiles


    # def load_set_from_file(filename):
    #     raw_set = set()
    #     path = os.path.join(FASTDB_PATH, filename)
    #     if not os.path.exists(path):
    #         print(f"Warning: {path} not found")
    #         return raw_set
    #     with open(path, 'r') as f:
    #         for line in f:
    #             line = line.strip()
    #             if not line or line.startswith('---') or 'data_id' in line.lower() or line.startswith('('):
    #                 continue
    #             if '|' not in line:
    #                 continue
    #             parts = line.split('|')
    #             if len(parts) < 1:
    #                 continue
    #             data_id = parts[0].strip()
    #             if data_id and not data_id.startswith('-'):
    #                 raw_set.add(data_id)
    #     print(f"Loaded {len(raw_set)} entries from {filename}")
    #     return raw_set

    cache['MSI'] = load_tile_set('T0S1P0.txt')
    cache['NDVI'] = load_tile_set('T3S1P1.txt')

    # Precompute normalized sets for fast lookup
    # cache['MSI'] = {normalize_filename(n) for n in cache['MSI_RAW']}
    # cache['NDVI'] = {normalize_filename(n) for n in cache['NDVI_RAW']}

    # print(f"Normalized MSI entries: {cache['MSI'][0]}, NDVI entries: {cache['NDVI'][0]}")
    print(f"Normalized MSI entries: {len(cache['MSI'])}, NDVI entries: {len(cache['NDVI'])}")
    if cache['MSI']:
        print(f"Sample MSI entry: {list(cache['MSI'])[0]}")
    if cache['NDVI']:
        print(f"Sample NDVI entry: {list(cache['NDVI'])[0]}")

def get_cached_match_sets():
    return cache['MSI'], cache['NDVI']

def check_name_in_cache(name, tile_set):
    if not name or not tile_set:
        return False

    tile_id, date_str = extract_tile_id(name)
    if not tile_id or not date_str:
        print(f"cannot extract tile/date from: {name[:60]}...")
        return False

    matched = (tile_id, date_str) in tile_set
    if matched:
        print(f"Match Found: {name}, date={date_str} --> tile {tile_id}")
    else:
        print(f"No Match Found: {name}, date={date_str} --> tile {tile_id}")

    return matched

    # norm_name = normalize_filename(name)

    # if not hasattr(check_name_in_cache, "_normalized_cache"):
    #     check_name_in_cache._normalized_cache = {}

    # cache_key = (id(dataset_set), dataset_id)

    # if cache_key not in check_name_in_cache._normalized_cache:
    #     norm_cache_set = {normalize_cache_name(n, dataset_id) for n in dataset_set}
    #     check_name_in_cache._normalized_cache[cache_key] = norm_cache_set
    #     print(f"Loaded normalised cache for {dataset_id} with {len(norm_cache_set)} items.")
    # norm_cache_set = check_name_in_cache._normalized_cache[cache_key]

    # if norm_name in norm_cache_set:
    #     print(f"Match Found for: {norm_name} in {dataset_id}")
    #     return True
    # else:
    #     print(f"No match for: {norm_name} in {dataset_id}")
    #     return False

def update_cache_background():
    thread = threading.Thread(target=update_cache_files, daemon=True)
    thread.start()

# ===== Data Processor =====
class DataProcessor:
    def __init__(self):
        pass

    def get_files(self, satellite):
        path = SATELLITE_PATHS[satellite]
        if satellite == "AWIFS":
            pattern = "awifs_data_*.xlsx"
        else:
            pattern = f"{satellite}_download_report_*.xlsx"
        files = glob.glob(os.path.join(path, pattern))
        print(f"Found {len(files)} files for {satellite}")
        return files

    def parse_file_date(self, filename, satellite):
        if satellite == "AWIFS":
            match = re.search(r"awifs_data_(\d{8})\.xlsx", filename)
        else:
            match = re.search(r"(\d{8})_(\d{6})", filename)
        if match:
            return datetime.strptime(match.group(1), "%Y%m%d")
        return None

    def load_file(self, satellite, filepath):
        try:
            if satellite == 'AWIFS':
                return pd.read_excel(filepath)
            else:
                summary = pd.read_excel(filepath, sheet_name='Summary')
                daily = pd.read_excel(filepath, sheet_name='Daily_Stats')
                products = pd.read_excel(filepath, sheet_name='Product_Details')
                return {'summary': summary, 'daily_stats': daily, 'product_details': products}
        except Exception as e:
            print(f"Error loading {filepath}: {e}")
            return None

    def filter_by_date_range(self, satellite, from_date, to_date):
        from_dt = datetime.strptime(from_date, "%Y-%m-%d")
        to_dt = datetime.strptime(to_date, "%Y-%m-%d")
        files = self.get_files(satellite)

        if satellite == 'AWIFS':
            dfs = []
            for f in files:
                d = self.parse_file_date(f, satellite)
                if d and from_dt <= d <= to_dt:
                    df = self.load_file(satellite, f)
                    if df is not None and not df.empty:
                        dfs.append(df)
            if dfs:
                combined = pd.concat(dfs, ignore_index=True)
                return {'products': combined, 'daily_stats': pd.DataFrame(), 'summary': {}}
            return None

        # For Sentinel-1 and Sentinel-2
        all_products = []
        all_daily = []
        summary = {}
        
        for f in files:
            d = self.parse_file_date(f, satellite)
            if d and from_dt <= d <= to_dt:
                data = self.load_file(satellite, f)
                if data:
                    all_products.append(data['product_details'])
                    all_daily.append(data['daily_stats'])
                    if not summary:
                        summary = self.parse_summary(data['summary'])
        
        if all_products:
            non_empty_products = [df for df in all_products if not df.empty]
            non_empty_daily = [df for df in all_daily if not df.empty]
            
            if non_empty_products:
                prods = pd.concat(non_empty_products, ignore_index=True)
            else:
                prods = pd.DataFrame()
            
            if non_empty_daily:
                dailies = pd.concat(non_empty_daily, ignore_index=True)
            else:
                dailies = pd.DataFrame()
            
            return {'products': prods, 'daily_stats': dailies, 'summary': summary}
        
        return None

    def parse_summary(self, summary_df):
        if summary_df is None or summary_df.empty:
            return {}
        result = {}
        for _, row in summary_df.iterrows():
            result[row['Parameter']] = row['Value']
        return result

    def get_statistics(self, df, satellite):
        if df.empty:
            return {'total': 0, 'downloaded': 0, 'failed': 0, 'downloading': 0, 'pending': 0}
        
        if satellite == "AWIFS":
            total = len(df)
            df['downloadstatus_lower'] = df['downloadstatus'].astype(str).str.lower()
            completed = len(df[df['downloadstatus_lower'] == 'completed'])
            failed = len(df[df['downloadstatus_lower'] == 'failed'])
            downloading = len(df[df['downloadstatus_lower'] == 'downloading'])
            pending = total - completed - failed - downloading
            return {'total': total, 'downloaded': completed, 'failed': failed, 
                   'downloading': downloading, 'pending': pending}
        else:
            total = len(df)
            downloaded = len(df[df['Download_Status'].isin(['Completed', 'Downloaded', 'Success'])])
            failed = len(df[df['Download_Status'] == 'Failed'])
            downloading = len(df[df['Download_Status'] == 'Downloading'])
            pending = total - downloaded - failed - downloading
            return {'total': total, 'downloaded': downloaded, 'failed': failed, 
                   'downloading': downloading, 'pending': pending}

    def prepare_map_data(self, satellite, df):
        features = []
        
        if satellite == "AWIFS":
            for _, row in df.iterrows():
                try:
                    coords = row['coordinates']
                    geom_type = row.get('geom_type', 'Polygon')
                    geojson_geom = {
                        "type": geom_type,
                        "coordinates": eval(coords) if isinstance(coords, str) else coords
                    }
                    features.append({
                        "type": "Feature",
                        "id": str(row['id']),
                        "geometry": geojson_geom,
                        "properties": {
                            "id": str(row['id']),
                            "collection": str(row.get('collection', '')),
                            "satellite": str(row.get('satellite', '')),
                            "sensor": str(row.get('sensor', '')),
                            "datetime": str(row.get('datetime', '')),
                            "downloadstatus": str(row.get('downloadstatus', '')),
                            "itemStatus": str(row.get('itemStatus', '')),
                        }
                    })
                except Exception as e:
                    print(f"Error processing AWIFS feature: {e}")
                    continue
        else:
            for _, row in df.iterrows():
                try:
                    geofootprint_str = row.get('GeoFootprint')
                    if pd.isna(geofootprint_str):
                        continue
                    
                    if isinstance(geofootprint_str, dict):
                        geofootprint = geofootprint_str
                    else:
                        geofootprint = eval(str(geofootprint_str))
                    
                    features.append({
                        "type": "Feature",
                        "id": str(row['Id']),
                        "geometry": geofootprint,
                        "properties": {
                            "name": str(row.get('Name', '')),
                            "status": str(row.get('Download_Status', '')),
                            "download_date": str(row.get('Download_Date', '')),
                            "content_length": float(row.get('ContentLength', 0)) if pd.notna(row.get('ContentLength')) else 0,
                            "download_time": float(row.get('Download_Time', 0)) if pd.notna(row.get('Download_Time')) else 0,
                            "download_speed": float(row.get('Download_Speed', 0)) if pd.notna(row.get('Download_Speed')) else 0,
                            "error_message": str(row.get('Error_Message', ''))
                        }
                    })
                except Exception as e:
                    print(f"Error processing Sentinel feature: {e}")
                    continue
        
        return {"type": "FeatureCollection", "features": features}

processor = DataProcessor()

# ===== Flask Routes =====
@app.route('/')
def index():
    """Main page - triggers cache update on load."""
    update_cache_background()
    return render_template('index.html')

@app.route('/api/search', methods=['POST'])
def api_search():
    """Search API endpoint."""
    data = request.json
    satellite_type = data.get('satellite_type', 'SENTINEL-1')
    from_date = data.get('from_date')
    to_date = data.get('to_date')

    if not from_date or not to_date:
        return jsonify({'error': 'Date range required'}), 400

    result = processor.filter_by_date_range(satellite_type, from_date, to_date)
    
    if not result or result['products'].empty:
        return jsonify({'error': 'No data found for the selected date range'}), 404

    df = result['products']

    # Apply status priority for Sentinel data
    if satellite_type in ['SENTINEL-1', 'SENTINEL-2'] and not df.empty:
        df['Download_Date'] = pd.to_datetime(df['Download_Date'], errors='coerce')
        status_priority = {
            'Failed': 3, 
            'Downloading': 4, 
            'Completed': 5, 
            'Downloaded': 5, 
            'Success': 5, 
            'Pending': 1
        }
        df['status_priority'] = df['Download_Status'].map(status_priority).fillna(0)
        df = df.sort_values(['Name', 'status_priority', 'Download_Date'], ascending=[True, False, False])
        df = df.drop_duplicates(subset=['Name'], keep='first')
        df = df.drop(columns=['status_priority'])
        df = df.reset_index(drop=True)

    # Add MSI/NDVI ticks only for Sentinel-2
    if satellite_type == "SENTINEL-2":

        MSI_Files, NDVI_Files = get_processed_files_sets()

        MSI_SET, NDVI_SET = get_cached_match_sets()

        print(f"Cache sets loaded: MSI = {len(MSI_Files)} tiles, NDVI={len(NDVI_Files)} tiles")
        print(f"Cache sets loaded: MSI = {len(MSI_SET)} tiles, NDVI={len(NDVI_SET)} tiles")

        df['MSI_L2A_Processed'] = df['Name'].apply(lambda n: '✔' if check_processed_file_exists(n, MSI_Files) else '')
        df['NDVI_Processed'] = df['Name'].apply(lambda n: '✔' if check_processed_file_exists(n, NDVI_Files) else '')


        df['MSI_L2A_DB'] = df['Name'].apply(lambda n: '✔' if check_name_in_cache(n, MSI_SET) else '')
        df['NDVI_DB'] = df['Name'].apply(lambda n: '✔' if check_name_in_cache(n, NDVI_SET) else '')

    statistics = processor.get_statistics(df, satellite_type)
    map_data = processor.prepare_map_data(satellite_type, df)

    # Clean data for JSON serialization
    for col in df.select_dtypes(include=['datetime64']).columns:
        df[col] = df[col].apply(lambda x: str(x) if pd.notna(x) else '')
    
    df = df.replace([np.inf, -np.inf], '')
    df = df.replace({pd.NaT: '', np.nan: ''})
    df = df.fillna('')

    columns = PRODUCT_COLUMNS[satellite_type]
    
    for col in columns:
        if col not in df.columns:
            df[col] = ''
    
    table_data = df[columns].to_dict('records')

    return jsonify({
        'statistics': statistics,
        'map_data': map_data,
        'table_data': table_data,
        'table_columns': columns,
    })

@app.route('/api/india_boundary')
def get_india_boundary():
    """Get India boundary GeoJSON."""
    try:
        gdf = gpd.read_file(SHAPEFILE_PATH)
        if gdf.crs and gdf.crs.to_epsg() != 4326:
            gdf = gdf.to_crs(epsg=4326)
        return jsonify(json.loads(gdf.to_json()))
    except Exception as e:
        print(f"Error loading shapefile: {e}")
        return jsonify({'type': 'FeatureCollection', 'features': []})

@app.route('/api/refresh_cache', methods=['POST'])
def refresh_cache():
    """Manual cache refresh endpoint."""
    update_cache_background()
    return jsonify({'status': 'Cache refresh initiated'})

@app.route('/api/cache_status')
def cache_status():
    """Get cache status."""
    return jsonify({
        'update_in_progress': cache['updating'],
        'last_updated': cache['last_updated'].isoformat() if cache['last_updated'] else None,
        'msi_count': len(cache['MSI']),
        'ndvi_count': len(cache['NDVI'])
    })

if __name__ == '__main__':
    print("=" * 60)
    print("Starting Sentinel Dashboard")
    print("=" * 60)
    print("Loading initial cache...")
    load_cache()  # crucial to load cache fully (normalized sets) before serving requests
    print("\nLoading processed files cache...")
    load_processed_files_cache()
    print("Cache loaded. Starting Flask server...")
    print("=" * 60)
    app.run(debug=True, host='0.0.0.0', port=1113)
