import os
import glob
import json
import re
import subprocess
import threading
from datetime import datetime, timedelta
from flask import Flask,Blueprint, render_template, jsonify, request
import pandas as pd
import geopandas as gpd
import numpy as np
import time
import pickle

import warnings
warnings.filterwarnings('ignore', category=FutureWarning)


app = Flask(__name__)

# sentinel_bp = Blueprint('Sentinel_Dashboard', __name__, url_prefix="/monitoring_sentinel", static_folder='static', template_folder='templates')

sentinel_bp = Blueprint('Sentinel_Dashboard', __name__, 
                        url_prefix="/monitoring_sentinel", 
                        static_folder='static', 
                        template_folder='templates')
# Paths configuration
EXCEL_PATH_S2 = '/home/sac/159_vol1/download_file_monitor/copernicus'
EXCEL_PATH_AWIFS = '/home/sac/159_vol1/download_file_monitor/bhoonidhi/awifs'
SHAPEFILE_PATH = '/home/sac/Mihir/sentinel_dashboard/data/india_shapefile/india_shapefile.shp'
FASTDB_PATH = '/home/sac/Mihir/sentinel_dashboard/data/fastdb'
SCRIPT_PATH = '/home/sac/Mihir/sentinel_dashboard/get_data.sh'


# Cache file paths
CACHE_DIR = '/home/sac/Mihir/sentinel_dashboard/data/cache'
PROCESSED_CACHE_FILE = os.path.join(CACHE_DIR, 'processed_files_cache.pkl')
FASTDB_CACHE_FILE = os.path.join(CACHE_DIR, 'fastdb_cache.pkl')


SATELLITE_PATHS = {
    'SENTINEL-1': EXCEL_PATH_S2,
    'SENTINEL-2': EXCEL_PATH_S2,
    'AWIFS': EXCEL_PATH_AWIFS,
}

PROCESSED_PATHS = {
    'MSI': '/mnt/115_data/T0/T0S1/T0S1P0',
    'NDVI': '/mnt/115_data/T3/T3S1/T3S1P1'
}

PRODUCT_COLUMNS = {
    'SENTINEL-1': ['Id', 'Name', 'ContentLength', 'ContentDate_Start', 'Download_Status',
                   'Download_Time', 'Download_Speed', 'Download_Date', 'Error_Message'],
    'SENTINEL-2': ['Id', 'Name', 'ContentLength', 'ContentDate_Start', 'Download_Status',
                   'Download_Time', 'Download_Speed', 'Download_Date', 
                   'MSI_L2A_Processed', 'MSI_L2A_DB', 'NDVI_Processed', 'NDVI_DB',
                   'Error_Message'],
    'AWIFS': ['id', 'collection', 'satellite', 'sensor', 'datetime', 'online',
              'itemStatus', 'coverage', 'isPartial', 'downloadstatus'],
}

# cache = {
#     'MSI': set(),
#     'NDVI': set(),
#     'updating': False,
#     'last_updated': None,
# }

# processed_files_cache = {
#     'MSI': set(),
#     'NDVI': set(),
#     'last_updated': None,
#     'next_update':None
# }
cache = {
    'MSI': set(),
    'NDVI': set(),
    'MSI_by_date': {},  # ✅ NEW: date -> set of (tile_id, date_str)
    'NDVI_by_date': {},  # ✅ NEW: date -> set of (tile_id, date_str)
    'updating': False,
    'last_updated': None,
}

processed_files_cache = {
    'MSI': set(),
    'NDVI': set(),
    'MSI_by_date': {},  # ✅ NEW: date -> set of (tile_id, date_str)
    'NDVI_by_date': {},  # ✅ NEW: date -> set of (tile_id, date_str)
    'last_updated': None,
    'next_update': None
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

def extract_tile_and_date(name):
    """
    Extract tile ID and date from product name.
    Handles multiple formats:
    - S2A_MSIL2A_20251014T052241_N0511_R062_T43QFD_20251014T083417.SAFE
    - SEN2B_MSI_zzz_03JUL2025_119_T44QQM_ESA_STUBBAOJD_20250703T072321_ndvi_20250703.tif
    
    Returns tuple: (tile_id, date_string) or (None, None)
    """
    if not name:
        return None, None
    
    # Extract tile ID: T followed by 2 digits and 3 letters
    tile_match = re.search(r'[tT](\d{2}[a-zA-Z]{3})', name, re.IGNORECASE)
    tile_id = tile_match.group(1).lower() if tile_match else None
    
    # Extract date: look for YYYYMMDD pattern (8 consecutive digits)
    # Use the LAST occurrence for processed files (appears at end: _ndvi_20250703)
    date_matches = re.findall(r'(\d{8})', name)
    date_str = date_matches[-1] if date_matches else None
    
    return tile_id, date_str

def scan_processed_files(base_path):
    """
    Scan directory for .tif files and extract tile+date combinations.
    Uses Python's os.walk for reliability.
    Returns set of (tile_id, date) tuples.
    """
    file_set = set()
    
    print(f"Scanning path: {base_path}")
    
    if not os.path.exists(base_path):
        print(f"✗ ERROR: Path does not exist: {base_path}")
        return file_set
    
    if not os.access(base_path, os.R_OK):
        print(f"✗ ERROR: No read permission for: {base_path}")
        return file_set
    
    print(f"✓ Path exists and is readable, starting scan...")
    
    try:
        tif_count = 0
        parsed_count = 0
        
        # Walk through directory tree
        for root, dirs, files in os.walk(base_path):
            for filename in files:
                if filename.endswith('.tif'):
                    tif_count += 1
                    
                    # Show progress every 5000 files
                    if tif_count % 5000 == 0:
                        print(f"  Processed {tif_count} .tif files, found {len(file_set)} unique tile+date combos...")
                    
                    # Extract tile and date from filename
                    tile_id, date_str = extract_tile_and_date(filename)
                    
                    if tile_id and date_str:
                        file_set.add((tile_id, date_str))
                        parsed_count += 1
                    elif tif_count <= 10:  # Debug first 10 unparseable files
                        print(f"  Could not extract tile/date from: {filename}")
        
        print(f"✓ Scanned {tif_count} .tif files total")
        print(f"✓ Successfully parsed {parsed_count} files")
        print(f"✓ Extracted {len(file_set)} unique tile+date combinations")
        
        # Show samples
        if file_set:
            samples = list(file_set)[:10]
            print(f"Sample extracted (tile, date): {samples}")
        else:
            print(f"✗ No valid tile+date combinations extracted")
            if tif_count > 0:
                print(f"  Files were found but tile/date extraction failed")
        
        return file_set
        
    except PermissionError as e:
        print(f"✗ Permission denied accessing {base_path}: {e}")
        return file_set
    except Exception as e:
        print(f"✗ Error scanning {base_path}: {e}")
        import traceback
        traceback.print_exc()
        return file_set


def should_update_processed_cache():
    if processed_files_cache['next_update'] is None:
        return True

    return datetime.now() >= processed_files_cache['next_update']

def save_processed_cache_to_disk():
    """Save processed files cache to disk using pickle."""
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        cache_data = {
            'MSI': processed_files_cache['MSI'],
            'NDVI': processed_files_cache['NDVI'],
            'MSI_by_date': processed_files_cache['MSI_by_date'],
            'NDVI_by_date': processed_files_cache['NDVI_by_date'],
            'last_updated': processed_files_cache['last_updated']
        }
        with open(PROCESSED_CACHE_FILE, 'wb') as f:
            pickle.dump(cache_data, f, protocol=pickle.HIGHEST_PROTOCOL)
        print(f"✓ Saved processed files cache to {PROCESSED_CACHE_FILE}")
    except Exception as e:
        print(f"✗ Error saving processed cache: {e}")


def load_processed_cache_from_disk():
    """Load processed files cache from disk."""
    try:
        if os.path.exists(PROCESSED_CACHE_FILE):
            with open(PROCESSED_CACHE_FILE, 'rb') as f:
                cache_data = pickle.load(f)
            
            processed_files_cache['MSI'] = cache_data['MSI']
            processed_files_cache['NDVI'] = cache_data['NDVI']
            processed_files_cache['MSI_by_date'] = cache_data['MSI_by_date']
            processed_files_cache['NDVI_by_date'] = cache_data['NDVI_by_date']
            processed_files_cache['last_updated'] = cache_data['last_updated']
            
            print(f"✓ Loaded processed files cache from disk")
            print(f"  MSI: {len(processed_files_cache['MSI'])} files")
            print(f"  NDVI: {len(processed_files_cache['NDVI'])} files")
            print(f"  Last updated: {processed_files_cache['last_updated']}")
            return True
        return False
    except Exception as e:
        print(f"✗ Error loading processed cache: {e}")
        return False


def load_processed_files_cache():
    """Scan directories and build cache (called by background thread)."""
    print("=" * 60)
    print("Scanning processed files on disk...")
    print("=" * 60)
    
    processed_files_cache['MSI'] = scan_processed_files(PROCESSED_PATHS['MSI'])
    processed_files_cache['NDVI'] = scan_processed_files(PROCESSED_PATHS['NDVI'])
    
    # ✅ Build date indexes
    print("Building date indexes for processed files...")
    processed_files_cache['MSI_by_date'] = build_date_index(processed_files_cache['MSI'])
    processed_files_cache['NDVI_by_date'] = build_date_index(processed_files_cache['NDVI'])
    print(f"✓ MSI index: {len(processed_files_cache['MSI_by_date'])} unique dates")
    print(f"✓ NDVI index: {len(processed_files_cache['NDVI_by_date'])} unique dates")
    
    processed_files_cache['last_updated'] = datetime.now()
    processed_files_cache['next_update'] = datetime.now() + timedelta(minutes=30)
    
    print(f"MSI processed files: {len(processed_files_cache['MSI'])}")
    print(f"NDVI processed files: {len(processed_files_cache['NDVI'])}")
    print(f"Next update schedule for: {processed_files_cache['next_update']}")
    
    # ✅ Save to disk after scanning
    save_processed_cache_to_disk()
    
    print("=" * 60)




def filter_cache_by_daterange(tile_date_set, from_date, to_date):
    """
    Filter tile+date cache to only include dates within range.
    Returns filtered set for faster lookups.
    """
    if not tile_date_set:
        return set()
    
    from_dt = datetime.strptime(from_date, "%Y%m%d").date() if isinstance(from_date, str) and len(from_date) == 8 else from_date
    to_dt = datetime.strptime(to_date, "%Y%m%d").date() if isinstance(to_date, str) and len(to_date) == 8 else to_date
    
    # Convert YYYYMMDD strings to date objects for comparison
    filtered = set()
    for tile_id, date_str in tile_date_set:
        try:
            date_obj = datetime.strptime(date_str, "%Y%m%d").date()
            if from_dt <= date_obj <= to_dt:
                filtered.add((tile_id, date_str))
        except:
            continue
    
    return filtered


def build_date_index(tile_date_set):
    """
    Build a date-indexed dictionary for fast lookups.
    Returns: {date_str: set((tile_id, date_str)), ...}
    """
    index = {}
    for tile_id, date_str in tile_date_set:
        if date_str not in index:
            index[date_str] = set()
        index[date_str].add((tile_id, date_str))
    return index


def filter_cache_by_daterange_fast(date_index, from_date, to_date):
    """
    Fast filter using pre-built date index.
    Returns filtered set for the date range.
    """
    if not date_index:
        return set()
    
    # Convert to YYYYMMDD format if needed
    if isinstance(from_date, str) and '-' in from_date:
        from_date = from_date.replace('-', '')
    if isinstance(to_date, str) and '-' in to_date:
        to_date = to_date.replace('-', '')
    
    # ✅ Fast: Only iterate through dates in range (4 dates vs 638K entries!)
    filtered = set()
    for date_str, entries in date_index.items():
        if from_date <= date_str <= to_date:
            filtered.update(entries)
    
    return filtered



def periodic_processed_files_update():
    """Background thread that updates cache every 30 minutes."""
    while True:
        try:
            # ✅ Wait 30 minutes (1800 seconds)
            time.sleep(1800)
            
            print("\n" + "=" * 60)
            print("30-minute processed files cache update triggered")
            print("=" * 60)
            
            # Scan and rebuild cache
            load_processed_files_cache()
            
        except Exception as e:
            print(f"Error in periodic update thread: {e}")
            import traceback
            traceback.print_exc()


def get_processed_files_sets():
    """Return the cached processed file sets."""
    return processed_files_cache['MSI'], processed_files_cache['NDVI']

def check_processed_file_exists(name, file_set):
    """
    Check if processed .tif file exists for this product name.
    Matches on tile ID + date.
    """
    if not name or not file_set:
        return False
    
    tile_id, date_str = extract_tile_and_date(name)
    if not tile_id or not date_str:
        return False
    
    matched = (tile_id, date_str) in file_set
    
    # Debug print (can be commented out)
    # if matched:
    #     print(f"✓ Processed file exists: tile={tile_id}, date={date_str}")
    
    return matched

def update_processed_files_background():
    """Update processed files cache in background thread."""
    thread = threading.Thread(target=load_processed_files_cache, daemon=True)
    thread.start()

def load_cache():
    """Load cache with tile+date combinations from FastDB text files."""
    def load_tile_date_set(filename):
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
                    tile_id, date_str = extract_tile_and_date(data_id)
                    if tile_id and date_str:
                        tiles.add((tile_id, date_str))
        
        print(f"Loaded {len(tiles)} tile+date entries from {filename}")
        return tiles

    cache['MSI'] = load_tile_date_set('T0S1P0.txt')
    cache['NDVI'] = load_tile_date_set('T3S1P1.txt')
    
    # ✅ Build date indexes
    print("Building date indexes for FastDB cache...")
    cache['MSI_by_date'] = build_date_index(cache['MSI'])
    cache['NDVI_by_date'] = build_date_index(cache['NDVI'])
    print(f"✓ MSI index: {len(cache['MSI_by_date'])} unique dates")
    print(f"✓ NDVI index: {len(cache['NDVI_by_date'])} unique dates")

    print(f"MSI FastDB entries: {len(cache['MSI'])}, NDVI FastDB entries: {len(cache['NDVI'])}")
    
    if cache['MSI']:
        samples = list(cache['MSI'])[:5]
        print(f"Sample MSI (tile, date): {samples}")
    if cache['NDVI']:
        samples = list(cache['NDVI'])[:5]
        print(f"Sample NDVI (tile, date): {samples}")


def get_cached_match_sets():
    """Return the cached MSI and NDVI tile+date sets from FastDB."""
    return cache['MSI'], cache['NDVI']

def check_name_in_cache(name, tile_date_set):
    """
    Check if product name's tile+date combination exists in FastDB cache.
    Only matches when BOTH tile ID AND date match.
    """
    if not name or not tile_date_set:
        return False
    
    tile_id, date_str = extract_tile_and_date(name)
    if not tile_id or not date_str:
        # print(f"✗ Cannot extract tile/date from: {name[:60]}...")
        return False
    
    matched = (tile_id, date_str) in tile_date_set
    
    # Debug print (can be commented out after verification)
    # if matched:
    #     print(f"✓ FastDB match: tile={tile_id}, date={date_str}")
    # else:
    #     print(f"✗ No FastDB match: tile={tile_id}, date={date_str}")
    
    return matched

def update_cache_background():
    """Run cache update in background thread."""
    thread = threading.Thread(target=update_cache_files, daemon=True)
    thread.start()

# ===== Data Processor =====
class DataProcessor:
    def __init__(self):
        self.excel_cache = {}  # ✅ Add Excel caching
        self.excel_cache_timestamp = {}  # ✅ Per-satellite timestamp
        self.excel_cache_ttl = 300  # 5 minutes

    def get_files(self, satellite):
        path = SATELLITE_PATHS[satellite]
        if satellite == "AWIFS":
            pattern = "awifs_data_*.xlsx"
        else:
            pattern = f"{satellite}_download_report_*.xlsx"
        files = glob.glob(os.path.join(path, pattern))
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
            filename = os.path.basename(filepath)
            if 'CRC-32' in str(e):
                print(f"⚠️ Skipping corrupted file: {filename} (CRC error)")
            elif 'mismatched tag' in str(e):
                print(f"⚠️ Skipping corrupted file: {filename} (XML error)")
            else:
                print(f"❌ Error loading {filename}: {e}")
            return None

    def load_all_excel_files(self, satellite_type, force_reload=False):
        """✅ NEW: Load all Excel files with caching."""
        import zipfile
        import xml.etree.ElementTree as ET
        
        cache_key = satellite_type
        current_time = time.time()
        
        # Check if cache is valid
        if (not force_reload and 
            cache_key in self.excel_cache and 
            cache_key in self.excel_cache_timestamp and
            (current_time - self.excel_cache_timestamp[cache_key]) < self.excel_cache_ttl):
            print(f"✅ Using cached Excel data for {satellite_type} ({len(self.excel_cache[cache_key])} products)")
            return self.excel_cache[cache_key]
        
        # Load fresh data
        print(f"🔄 Loading Excel files for {satellite_type}...")
        load_start = time.time()
        
        files = self.get_files(satellite_type)
        print(f"📂 Found {len(files)} files for {satellite_type}")
        
        if satellite_type == 'AWIFS':
            all_data = []
            for f in files:
                df = self.load_file(satellite_type, f)
                if df is not None and not df.empty:
                    all_data.append(df)
            
            if all_data:
                combined_df = pd.concat(all_data, ignore_index=True)
            else:
                return None
        else:
            # Sentinel-1 and Sentinel-2
            all_products = []
            loaded_count = 0
            
            for f in files:
                data = self.load_file(satellite_type, f)
                if data and 'product_details' in data:
                    all_products.append(data['product_details'])
                    loaded_count += 1
            
            print(f"📊 Loaded {loaded_count}/{len(files)} Excel files successfully")
            
            if all_products:
                non_empty = [df for df in all_products if not df.empty and len(df.columns) > 0]
                if non_empty:
                    combined_df = pd.concat(non_empty, ignore_index=True)
                    print(f"📦 Total products: {len(combined_df)}")
                else:
                    return None
            else:
                return None
        
        # Cache the result
        self.excel_cache[cache_key] = combined_df
        self.excel_cache_timestamp[cache_key] = current_time
        
        print(f"⏱️ Excel loading took {time.time() - load_start:.2f}s (cached for {self.excel_cache_ttl}s)")
        
        return combined_df

    def filter_by_date_range(self, satellite, from_date, to_date):
        """✅ OPTIMIZED: Use cached Excel data."""
        import time
        start_time = time.time()
        
        from_dt = datetime.strptime(from_date, "%Y-%m-%d")
        to_dt = datetime.strptime(to_date, "%Y-%m-%d")
        
        print(f"🔍 Searching {satellite} from {from_date} to {to_date}")

        # ✅ Use cached data
        combined_df = self.load_all_excel_files(satellite)
        
        if combined_df is None or combined_df.empty:
            return None

        if satellite == 'AWIFS':
            # Filter by actual datetime column
            if 'datetime' in combined_df.columns:
                combined_df['datetime'] = pd.to_datetime(combined_df['datetime'], errors='coerce')
                combined_df = combined_df[
                    (combined_df['datetime'].dt.date >= from_dt.date()) &
                    (combined_df['datetime'].dt.date <= to_dt.date())
                ]
                print(f"✅ Found {len(combined_df)} AWIFS products in date range")
            print(f"⏱️ filter_by_date_range took {time.time() - start_time:.2f}s")
            return {'products': combined_df, 'daily_stats': pd.DataFrame(), 'summary': {}}

        # For Sentinel: Filter by ContentDate_Start
        print(f"📊 Total products before date filter: {len(combined_df)}")
        
        if 'ContentDate_Start' in combined_df.columns:
            combined_df['ContentDate_Start'] = pd.to_datetime(combined_df['ContentDate_Start'], errors='coerce')
            
            min_date = combined_df['ContentDate_Start'].min()
            max_date = combined_df['ContentDate_Start'].max()
            print(f"📅 Data contains dates from {min_date} to {max_date}")
            
            combined_df = combined_df[
                (combined_df['ContentDate_Start'].dt.date >= from_dt.date()) &
                (combined_df['ContentDate_Start'].dt.date <= to_dt.date())
            ]
            print(f"✅ Products after date filter: {len(combined_df)}")
        else:
            print("⚠️ ContentDate_Start column not found, extracting from Name...")
            def get_product_date(name):
                tile_id, date_str = extract_tile_and_date(name)
                if date_str:
                    try:
                        return datetime.strptime(date_str, '%Y%m%d').date()
                    except:
                        pass
                return None
            
            combined_df['_product_date'] = combined_df['Name'].apply(get_product_date)
            combined_df = combined_df[combined_df['_product_date'].notna()]
            
            combined_df = combined_df[
                (combined_df['_product_date'] >= from_dt.date()) &
                (combined_df['_product_date'] <= to_dt.date())
            ]
            print(f"✅ Products after date filter (from Name): {len(combined_df)}")
            combined_df = combined_df.drop(columns=['_product_date'])
        
        print(f"⏱️ filter_by_date_range took {time.time() - start_time:.2f}s")
        
        return {'products': combined_df, 'daily_stats': pd.DataFrame(), 'summary': {}}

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
# @app.route('/')
# @sentinel_bp.route('/')
# def index():
#     """Main page - triggers cache update on load."""
#     update_cache_background()
#     # return render_template('index.html', )
#     return render_template('index.html', user='Admin', url_prefix="/monitoring_sentinel")


class SatelliteProcessor:
    def __init__(self, excel_files_dir):
        self.excel_files_dir = excel_files_dir
        self.excel_cache = {}  # ✅ Add cache
        self.excel_cache_timestamp = None
        self.excel_cache_ttl = 300  # 5 minutes
    
    def load_excel_files(self, satellite_type, force_reload=False):
        """Load Excel files with caching."""
        cache_key = satellite_type
        current_time = time.time()
        
        # Check if cache is valid
        if (not force_reload and 
            cache_key in self.excel_cache and 
            self.excel_cache_timestamp and 
            (current_time - self.excel_cache_timestamp) < self.excel_cache_ttl):
            print(f"✅ Using cached Excel data for {satellite_type} ({len(self.excel_cache[cache_key])} products)")
            return self.excel_cache[cache_key]
        
        # Load fresh data
        print(f"🔄 Loading Excel files for {satellite_type}...")
        load_start = time.time()
        
        # Your existing Excel loading code here
        pattern = f"{satellite_type}_download_report_*.xlsx"
        excel_files = glob.glob(os.path.join(self.excel_files_dir, pattern))
        excel_files.sort(reverse=True)
        
        print(f"📂 Found {len(excel_files)} files for {satellite_type}")
        
        all_data = []
        loaded_count = 0
        
        for excel_file in excel_files:
            try:
                df = pd.read_excel(excel_file)
                if not df.empty:
                    all_data.append(df)
                    loaded_count += 1
            except zipfile.BadZipFile:
                print(f"⚠️ Skipping corrupted file: {os.path.basename(excel_file)} (CRC error)")
            except ET.ParseError:
                print(f"⚠️ Skipping corrupted file: {os.path.basename(excel_file)} (XML error)")
            except Exception as e:
                print(f"⚠️ Error loading {os.path.basename(excel_file)}: {str(e)}")
        
        if not all_data:
            return None
        
        combined_df = pd.concat(all_data, ignore_index=True)
        print(f"📊 Loaded {loaded_count}/{len(excel_files)} Excel files successfully")
        print(f"📦 Total products before date filter: {len(combined_df)}")
        
        # Cache the result
        self.excel_cache[cache_key] = combined_df
        self.excel_cache_timestamp = current_time
        
        print(f"⏱️ Excel loading took {time.time() - load_start:.2f}s")
        
        return combined_df
    
    def filter_by_date_range(self, satellite_type, from_date, to_date):
        """Filter satellite data by date range."""
        import time
        start_time = time.time()
        
        # ✅ Use cached Excel data
        combined_df = self.load_excel_files(satellite_type)
        
        if combined_df is None or combined_df.empty:
            return None
        
        # Rest of your existing filtering code...
        if 'Download_Date' in combined_df.columns:
            combined_df['Download_Date'] = pd.to_datetime(combined_df['Download_Date'], errors='coerce')
        
        from_datetime = pd.to_datetime(from_date)
        to_datetime = pd.to_datetime(to_date) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
        
        if 'Download_Date' in combined_df.columns:
            date_col = 'Download_Date'
        elif 'ContentDate_Start' in combined_df.columns:
            date_col = 'ContentDate_Start'
            combined_df[date_col] = pd.to_datetime(combined_df[date_col], errors='coerce')
        else:
            return None
        
        min_date = combined_df[date_col].min()
        max_date = combined_df[date_col].max()
        print(f"📅 Data contains dates from {min_date} to {max_date}")
        
        filtered_df = combined_df[
            (combined_df[date_col] >= from_datetime) & 
            (combined_df[date_col] <= to_datetime)
        ].copy()
        
        print(f"✅ Products after date filter: {len(filtered_df)}")
        print(f"⏱️ filter_by_date_range took {time.time() - start_time:.2f}s")
        
        return {
            'products': filtered_df,
            'date_range': {
                'from': from_date,
                'to': to_date
            }
        }



@sentinel_bp.route('/')
def index():
    """Main page - triggers cache update on load."""
    update_cache_background()
    # ✅ FIXED: Changed url_prefix
    return render_template('index.html', user='Admin', url_prefix="/monitoring_sentinel")

@sentinel_bp.route('/api/search', methods=['POST'])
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
    # Add MSI/NDVI ticks only for Sentinel-2
    # Add MSI/NDVI ticks only for Sentinel-2
    # Add MSI/NDVI ticks only for Sentinel-2
    if satellite_type == "SENTINEL-2":
        import time
        start_time = time.time()
        
        # Extract tile+date
        t1 = time.time()
        tile_dates_list = df['Name'].apply(extract_tile_and_date).tolist()
        df['_tile_id'] = [td[0] for td in tile_dates_list]
        df['_date_str'] = [td[1] for td in tile_dates_list]
        print(f"⏱️ Tile extraction took {time.time() - t1:.2f}s")
        
        t2 = time.time()
        from_date_str = from_date.replace('-', '')
        to_date_str = to_date.replace('-', '')
        
        MSI_FILES_FILTERED = filter_cache_by_daterange_fast(processed_files_cache['MSI_by_date'], from_date_str, to_date_str)
        NDVI_FILES_FILTERED = filter_cache_by_daterange_fast(processed_files_cache['NDVI_by_date'], from_date_str, to_date_str)
        MSI_DB_FILTERED = filter_cache_by_daterange_fast(cache['MSI_by_date'], from_date_str, to_date_str)
        NDVI_DB_FILTERED = filter_cache_by_daterange_fast(cache['NDVI_by_date'], from_date_str, to_date_str)
        print(f"⏱️ Cache filtering took {time.time() - t2:.2f}s")

        print(f"🔍 Filtered caches: MSI_Files={len(MSI_FILES_FILTERED)}, NDVI_Files={len(NDVI_FILES_FILTERED)}, MSI_DB={len(MSI_DB_FILTERED)}, NDVI_DB={len(NDVI_DB_FILTERED)}")

        # ✅ Use pandas merge instead of list comprehension
        t3 = time.time()
        msi_files_df = pd.DataFrame(list(MSI_FILES_FILTERED), columns=['_tile_id', '_date_str'])
        msi_files_df['MSI_L2A_Processed'] = '✔'
        
        ndvi_files_df = pd.DataFrame(list(NDVI_FILES_FILTERED), columns=['_tile_id', '_date_str'])
        ndvi_files_df['NDVI_Processed'] = '✔'
        
        msi_db_df = pd.DataFrame(list(MSI_DB_FILTERED), columns=['_tile_id', '_date_str'])
        msi_db_df['MSI_L2A_DB'] = '✔'
        
        ndvi_db_df = pd.DataFrame(list(NDVI_DB_FILTERED), columns=['_tile_id', '_date_str'])
        ndvi_db_df['NDVI_DB'] = '✔'
        print(f"⏱️ DataFrame creation took {time.time() - t3:.2f}s")
        
        # Fast merges
        t4 = time.time()
        df = df.merge(msi_files_df, on=['_tile_id', '_date_str'], how='left')
        df = df.merge(ndvi_files_df, on=['_tile_id', '_date_str'], how='left')
        df = df.merge(msi_db_df, on=['_tile_id', '_date_str'], how='left')
        df = df.merge(ndvi_db_df, on=['_tile_id', '_date_str'], how='left')
        
        # Fill NaN with empty string
        df['MSI_L2A_Processed'] = df['MSI_L2A_Processed'].fillna('')
        df['NDVI_Processed'] = df['NDVI_Processed'].fillna('')
        df['MSI_L2A_DB'] = df['MSI_L2A_DB'].fillna('')
        df['NDVI_DB'] = df['NDVI_DB'].fillna('')
        
        # Clean up temp columns
        df.drop(columns=['_tile_id', '_date_str'], inplace=True)
        print(f"⏱️ Merge operations took {time.time() - t4:.2f}s")
        
        print(f"⏱️ MSI/NDVI check took {time.time() - start_time:.2f}s")





    statistics = processor.get_statistics(df, satellite_type)
    map_data = processor.prepare_map_data(satellite_type, df)

    # Clean data for JSON serialization
    for col in df.select_dtypes(include=['datetime64']).columns:
        df[col] = df[col].apply(lambda x: str(x) if pd.notna(x) else '')
    
    # df = df.replace([np.inf, -np.inf], '')
    df = df.replace([np.inf, -np.inf], '').infer_objects(copy=False)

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

@sentinel_bp.route('/api/chart_data', methods=['POST'])
def get_chart_data():
    """Get date-wise aggregated data for charts."""
    import time
    start_time = time.time()
    
    data = request.json
    satellite_type = data.get('satellite_type', 'SENTINEL-2')
    from_date = data.get('from_date')
    to_date = data.get('to_date')

    if not from_date or not to_date:
        return jsonify({'error': 'Date range required'}), 400

    t1 = time.time()
    result = processor.filter_by_date_range(satellite_type, from_date, to_date)
    print(f"⏱️ filter_by_date_range took {time.time() - t1:.2f}s")
    
    if not result or result['products'].empty:
        return jsonify({'error': 'No data found'}), 404

    df = result['products']

    if satellite_type in ['SENTINEL-1', 'SENTINEL-2'] and not df.empty:
        print(f"📊 Chart - Products before deduplication: {len(df)}")
        
        t2 = time.time()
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
        print(f"⏱️ Deduplication took {time.time() - t2:.2f}s")
        
        print(f"✅ Chart - Products after deduplication: {len(df)}")

    # Extract date from ContentDate_Start (vectorized)
    t3 = time.time()
    if 'ContentDate_Start' in df.columns:
        df['date'] = pd.to_datetime(df['ContentDate_Start'], errors='coerce').dt.strftime('%Y-%m-%d')
    else:
        def extract_date(row):
            name = row.get('Name', '')
            tile_id, date_str = extract_tile_and_date(name)
            if date_str:
                try:
                    return pd.to_datetime(date_str, format='%Y%m%d').strftime('%Y-%m-%d')
                except:
                    pass
            return None
        df['date'] = df.apply(extract_date, axis=1)
    
    df = df[df['date'].notna()]
    print(f"⏱️ Date extraction took {time.time() - t3:.2f}s")
    
    # ✅ NEW APPROACH: Use pandas merge instead of set lookups
    if satellite_type == 'SENTINEL-2':
        check_start = time.time()
        
        # Extract tile+date once for all products
        t4 = time.time()
        tile_dates_list = df['Name'].apply(extract_tile_and_date).tolist()
        df['_tile_id'] = [td[0] for td in tile_dates_list]
        df['_date_str'] = [td[1] for td in tile_dates_list]
        print(f"⏱️   - Tile extraction took {time.time() - t4:.2f}s")
        
        # Pre-filter caches by date range
        t5 = time.time()
        from_date_str = from_date.replace('-', '')
        to_date_str = to_date.replace('-', '')
        
        MSI_FILES = filter_cache_by_daterange_fast(processed_files_cache['MSI_by_date'], from_date_str, to_date_str)
        NDVI_FILES = filter_cache_by_daterange_fast(processed_files_cache['NDVI_by_date'], from_date_str, to_date_str)
        MSI_DB = filter_cache_by_daterange_fast(cache['MSI_by_date'], from_date_str, to_date_str)
        NDVI_DB = filter_cache_by_daterange_fast(cache['NDVI_by_date'], from_date_str, to_date_str)
        print(f"⏱️   - Cache filtering took {time.time() - t5:.2f}s")
        
        print(f"🔍 Filtered caches for chart: MSI_Files={len(MSI_FILES)}, NDVI_Files={len(NDVI_FILES)}, MSI_DB={len(MSI_DB)}, NDVI_DB={len(NDVI_DB)}")
        
        # ✅ Convert sets to DataFrames for fast merge
        t6 = time.time()
        msi_files_df = pd.DataFrame(list(MSI_FILES), columns=['_tile_id', '_date_str'])
        msi_files_df['_msi_processed'] = True
        
        ndvi_files_df = pd.DataFrame(list(NDVI_FILES), columns=['_tile_id', '_date_str'])
        ndvi_files_df['_ndvi_processed'] = True
        
        msi_db_df = pd.DataFrame(list(MSI_DB), columns=['_tile_id', '_date_str'])
        msi_db_df['_msi_db'] = True
        
        ndvi_db_df = pd.DataFrame(list(NDVI_DB), columns=['_tile_id', '_date_str'])
        ndvi_db_df['_ndvi_db'] = True
        print(f"⏱️   - DataFrame creation took {time.time() - t6:.2f}s")
        
        # ✅ Fast merge operations
        t7 = time.time()
        df = df.merge(msi_files_df, on=['_tile_id', '_date_str'], how='left')
        df = df.merge(ndvi_files_df, on=['_tile_id', '_date_str'], how='left')
        df = df.merge(msi_db_df, on=['_tile_id', '_date_str'], how='left')
        df = df.merge(ndvi_db_df, on=['_tile_id', '_date_str'], how='left')
        
        # Fill NaN with False
        df['_msi_processed'] = df['_msi_processed'].fillna(False)
        df['_ndvi_processed'] = df['_ndvi_processed'].fillna(False)
        df['_msi_db'] = df['_msi_db'].fillna(False)
        df['_ndvi_db'] = df['_ndvi_db'].fillna(False)
        print(f"⏱️   - Merge operations took {time.time() - t7:.2f}s")
        
        print(f"⏱️ Cache checks took {time.time() - check_start:.2f}s for {len(df)} products")
    
    # Count downloaded (vectorized)
    t8 = time.time()
    df['_is_downloaded'] = df['Download_Status'].isin(['Completed', 'Downloaded', 'Success'])
    
    # Group by date and aggregate
    chart_data = []
    
    for date, group in df.groupby('date'):
        row = {
            'date': date,
            'downloaded': int(group['_is_downloaded'].sum()),
            'total': int(len(group))
        }
        
        if satellite_type == 'SENTINEL-2':
            row['processed_msi'] = int(group['_msi_processed'].sum())
            row['processed_ndvi'] = int(group['_ndvi_processed'].sum())
            row['db_msi'] = int(group['_msi_db'].sum())
            row['db_ndvi'] = int(group['_ndvi_db'].sum())
        else:
            row['processed_msi'] = 0
            row['processed_ndvi'] = 0
            row['db_msi'] = 0
            row['db_ndvi'] = 0
        
        chart_data.append(row)
    
    # Clean up temporary columns
    temp_cols = ['_tile_id', '_date_str', '_msi_processed', '_ndvi_processed', '_msi_db', '_ndvi_db', '_is_downloaded']
    df.drop(columns=[col for col in temp_cols if col in df.columns], inplace=True)
    
    chart_data.sort(key=lambda x: x['date'])
    print(f"⏱️ Grouping and aggregation took {time.time() - t8:.2f}s")
    
    print(f"✅ Chart generated in {time.time() - start_time:.2f}s with {len(chart_data)} dates")
    
    return jsonify({'chart_data': chart_data})







@sentinel_bp.route('/api/india_boundary')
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

@sentinel_bp.route('/api/refresh_cache', methods=['POST'])
def refresh_cache():
    """Manual cache refresh endpoint."""
    update_cache_background()
    return jsonify({'status': 'Cache refresh initiated'})

@sentinel_bp.route('/api/refresh_processed_files', methods=['POST'])
def refresh_processed_files():
    """Manual refresh of processed files cache."""
    update_processed_files_background()
    return jsonify({'status': 'Processed files cache refresh initiated'})

@sentinel_bp.route('/api/cache_status')
def cache_status():
    """Get cache status."""
    return jsonify({
        'update_in_progress': cache['updating'],
        'last_updated': cache['last_updated'].isoformat() if cache['last_updated'] else None,
        'msi_count': len(cache['MSI']),
        'ndvi_count': len(cache['NDVI']),
        'msi_processed_count': len(processed_files_cache['MSI']),
        'ndvi_processed_count': len(processed_files_cache['NDVI'])
    })


app.register_blueprint(sentinel_bp)

if __name__ == '__main__':
    print("=" * 60)
    print("Starting Sentinel Dashboard")
    print("=" * 60)
    
    print("Loading FastDB cache...")
    load_cache()
    
    print("\nLoading processed files cache...")
    
    # ✅ Try to load from disk first (instant!)
    if load_processed_cache_from_disk():
        # Check if cache is stale (> 30 minutes old)
        if processed_files_cache['last_updated']:
            age = datetime.now() - processed_files_cache['last_updated']
            if age.total_seconds() > 1800:  # 30 minutes
                print(f"⚠️ Cache is {age.total_seconds()/60:.1f} minutes old, scheduling refresh...")
                processed_files_cache['next_update'] = datetime.now() + timedelta(seconds=30)
            else:
                print(f"✓ Cache is fresh ({age.total_seconds()/60:.1f} minutes old)")
                processed_files_cache['next_update'] = processed_files_cache['last_updated'] + timedelta(minutes=30)
    else:
        # ✅ No cache file exists, do full scan now
        print("No cache file found, performing initial scan...")
        load_processed_files_cache()

    print("\nStarting 30-minute background update thread...")
    periodic_thread = threading.Thread(target=periodic_processed_files_update, daemon=True)
    periodic_thread.start()
    
    print("\nAll caches loaded. Starting Flask server...")
    print("=" * 60)
    app.run(debug=True, host='0.0.0.0', port=1113)

