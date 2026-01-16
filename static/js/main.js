let map;
let vectorSource;
let vectorLayer;
let indiaBoundaryLayer;
let selectedSatellite = 'SENTINEL-2';
let currentData = null;
let currentPage = 1;
let rowsPerPage = 50;
let sortColumn = null;
let sortDirection = 'asc';
let searchQuery = '';
let selectedFeatureId = null;
let tooltipOverlay;
let tableColumns = [];
let statsChart = null;
let currentChartData = null;

// ✅ FIXED: Correct API base path
const API_BASE = '/monitoring_sentinel';

// Column display name mapping
function getDisplayColumnName(col) {
    const displayNames = {
        'id': 'ID',
        'Id': 'ID',
        'Name': 'Product Name',
        'collection': 'Collection',
        'satellite': 'Satellite',
        'sensor': 'Sensor',
        'datetime': 'Date Time',
        'online': 'Online',
        'itemStatus': 'Item Status',
        'coverage': 'Coverage',
        'isPartial': 'Partial',
        'downloadstatus': 'Download Status',
        'ContentLength': 'Size',
        'ContentDate_Start': 'Content Date',
        'Download_Status': 'Status',
        'Download_Time': 'Download Time',
        'Download_Speed': 'Download Speed',
        'Download_Date': 'Downloaded On',
        'MSI_L2A_Processed':'MSI-L2A(Processed)',
        'MSI_L2A_DB': 'MSI-L2A (DB)',
        'NDVI_Processed':'NDVI(Processed)',
        'NDVI_DB': 'NDVI(DB)',
        'Error_Message': 'Error Message'
    };
    
    return displayNames[col] || col.replace(/_/g, ' ').toUpperCase();
}

// Initialize the application
document.addEventListener('DOMContentLoaded', function() {
    initializeMap();
    loadIndiaBoundary();
    setupEventListeners();
    setDefaultDates();
    checkCacheStatus();
    setupTabs();
    setupChartFilters();
    
    // auto-trigger search on page load
    document.getElementById('search-btn').click();
});

// Initialize OpenLayers map
function initializeMap() {
    vectorSource = new ol.source.Vector();
    
    vectorLayer = new ol.layer.Vector({
        source: vectorSource,
        style: function(feature) {
            return getFeatureStyle(feature);
        }
    });
    
    map = new ol.Map({
        target: 'map',
        layers: [
            new ol.layer.Tile({
                source: new ol.source.OSM()
            }),
            vectorLayer
        ],
        view: new ol.View({
            center: ol.proj.fromLonLat([78.9629, 22.6937]),
            zoom: 4.5
        })
    });
    
    map.on('click', function(evt) {
        const feature = map.forEachFeatureAtPixel(evt.pixel, function(feature) {
            return feature;
        });
        
        if (feature) {
            highlightFeature(feature);
            showPopup(feature, evt.coordinate);
        }
    });
    
    addMapTooltip();
}

// Add tooltip on hover
function addMapTooltip() {
    const tooltipElement = document.createElement('div');
    tooltipElement.className = 'ol-tooltip';
    tooltipElement.style.display = 'none';
    
    tooltipOverlay = new ol.Overlay({
        element: tooltipElement,
        offset: [10, 0],
        positioning: 'bottom-left'
    });
    map.addOverlay(tooltipOverlay);

    map.on('pointermove', function(evt) {
        const feature = map.forEachFeatureAtPixel(evt.pixel, function(feature) { 
            return feature; 
        });
        
        if (feature) {
            const props = feature.getProperties();
            const name = props.name || props.id || 'Unknown';
            tooltipElement.innerHTML = '<b>' + truncateText(name) + '</b>';
            tooltipOverlay.setPosition(evt.coordinate);
            tooltipElement.style.display = 'block';
            map.getTargetElement().style.cursor = 'pointer';
        } else {
            tooltipElement.style.display = 'none';
            tooltipOverlay.setPosition(undefined);
            map.getTargetElement().style.cursor = '';
        }
    });
}

// Load India boundary
function loadIndiaBoundary() {
    fetch(`${API_BASE}/api/india_boundary`)
        .then(response => response.json())
        .then(data => {
            const features = new ol.format.GeoJSON().readFeatures(data, {
                featureProjection: 'EPSG:3857'
            });
            
            indiaBoundaryLayer = new ol.layer.Vector({
                source: new ol.source.Vector({
                    features: features
                }),
                style: new ol.style.Style({
                    stroke: new ol.style.Stroke({
                        color: '#2563eb',
                        width: 2
                    }),
                    fill: new ol.style.Fill({
                        color: 'rgba(37, 99, 235, 0.05)'
                    })
                })
            });
            
            map.getLayers().insertAt(1, indiaBoundaryLayer);
        })
        .catch(error => {
            console.error('Error loading India boundary:', error);
        });
}

// Get feature style based on status
function getFeatureStyle(feature) {
    const props = feature.getProperties();
    const status = props.status || props.downloadstatus || 'pending';
    let color, strokeColor;
    
    if (['Completed', 'Downloaded', 'Success', 'completed'].includes(status)) {
        color = 'rgba(16, 185, 129, 0.6)';
        strokeColor = '#10b981';
    } else if (['Failed', 'failed'].includes(status)) {
        color = 'rgba(239, 68, 68, 0.6)';
        strokeColor = '#ef4444';
    } else if (['Downloading', 'downloading'].includes(status)) {
        color = 'rgba(6, 182, 212, 0.6)';
        strokeColor = '#06b6d4';
    } else {
        color = 'rgba(245, 158, 11, 0.6)';
        strokeColor = '#f59e0b';
    }
    
    const isSelected = feature.getId() === selectedFeatureId;
    
    return new ol.style.Style({
        stroke: new ol.style.Stroke({
            color: isSelected ? '#ffffff' : strokeColor,
            width: isSelected ? 4 : 2
        }),
        fill: new ol.style.Fill({
            color: color
        })
    });
}

// Check cache status
function checkCacheStatus() {
    fetch(`${API_BASE}/api/cache_status`)
        .then(response => {
            if (!response.ok) {
                throw new Error('Cache status endpoint not available');
            }
            return response.json();
        })
        .then(data => {
            if (data.update_in_progress) {
                const statusBar = document.getElementById('cache-status-bar');
                if (statusBar) {
                    statusBar.style.display = 'block';
                    document.getElementById('cache-status-text').textContent = 'Updating database cache...';
                }
                setTimeout(checkCacheStatus, 2000);
            } else {
                const statusBar = document.getElementById('cache-status-bar');
                if (statusBar) {
                    statusBar.style.display = 'none';
                }
                if (data.last_updated) {
                    console.log(`Cache last updated: ${data.last_updated}`);
                }
                console.log(`MSI entries: ${data.msi_count}, NDVI entries: ${data.ndvi_count}`);
            }
        })
        .catch(error => {
            console.error('Cache status check failed:', error);
        });
}

// Refresh cache manually
function refreshCache() {
    const btn = document.getElementById('refresh-cache-btn');
    if (!btn) return;
    
    const icon = btn.querySelector('i');
    btn.disabled = true;
    icon.classList.add('fa-spin');
    
    fetch(`${API_BASE}/api/refresh_cache`, { method: 'POST' })
        .then(response => response.json())
        .then(data => {
            console.log(data.status);
            const statusBar = document.getElementById('cache-status-bar');
            if (statusBar) {
                statusBar.style.display = 'block';
                document.getElementById('cache-status-text').textContent = 'Database cache refresh initiated...';
            }
            checkCacheStatus();
            
            setTimeout(() => {
                btn.disabled = false;
                icon.classList.remove('fa-spin');
            }, 3000);
        })
        .catch(error => {
            console.error('Error refreshing cache:', error);
            btn.disabled = false;
            icon.classList.remove('fa-spin');
        });
}

// Setup event listeners
function setupEventListeners() {
    // Satellite selection
    document.querySelectorAll('.btn-satellite').forEach(btn => {
        btn.addEventListener('click', function() {
            document.querySelectorAll('.btn-satellite').forEach(b => b.classList.remove('active'));
            this.classList.add('active');
            selectedSatellite = this.dataset.satellite;
        });
    });
    
    // Search button
    document.getElementById('search-btn').addEventListener('click', performSearch);
    
    // Refresh cache button
    const refreshBtn = document.getElementById('refresh-cache-btn');
    if (refreshBtn) {
        refreshBtn.addEventListener('click', refreshCache);
    }
    
    // Status filters
    document.querySelectorAll('.status-filter').forEach(checkbox => {
        checkbox.addEventListener('change', applyFilters);
    });
    
    // Table search
    document.getElementById('table-search').addEventListener('input', function(e) {
        searchQuery = e.target.value.toLowerCase();
        currentPage = 1;
        renderTable();
    });
    
    // Pagination
    document.getElementById('prev-page').addEventListener('click', function() {
        if (currentPage > 1) {
            currentPage--;
            renderTable();
        }
    });
    
    document.getElementById('next-page').addEventListener('click', function() {
        const totalPages = Math.ceil(getFilteredData().length / rowsPerPage);
        if (currentPage < totalPages) {
            currentPage++;
            renderTable();
        }
    });
    
    // Export button
    document.getElementById('export-btn').addEventListener('click', exportToCSV);
}

// Set default dates (last 3 days)
function setDefaultDates() {
    const today = new Date();
    const lastWeek = new Date(today.getTime() - 7 * 24 * 60 * 60 * 1000);
    
    document.getElementById('to-date').valueAsDate = today;
    document.getElementById('from-date').valueAsDate = lastWeek;
}

// ✅ FIXED: Single performSearch function with optional chart data
function performSearch() {
    const fromDate = document.getElementById('from-date').value;
    const toDate = document.getElementById('to-date').value;
    
    if (!fromDate || !toDate) {
        alert('Please select both from and to dates');
        return;
    }
    
    showLoading(true);
    
    fetch(`${API_BASE}/api/search`, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify({
            satellite_type: selectedSatellite,
            from_date: fromDate,
            to_date: toDate
        })
    })
    .then(response => {
        if (!response.ok) {
            throw new Error('No data found for the selected date range');
        }
        return response.json();
    })
    .then(data => {
        currentData = data;
        tableColumns = data.table_columns || [];
        updateStatistics(data.statistics);
        loadMapData(data.map_data);
        renderTableHead();
        renderTable();
        showLoading(false);
        
        // ✅ Fetch chart data in background (optional, won't break if fails)
        fetchChartData(fromDate, toDate);
    })
    .catch(error => {
        console.error('Error:', error);
        alert(error.message);
        showLoading(false);
    });
}

// Update statistics
function updateStatistics(stats) {
    document.getElementById('stat-total').textContent = stats.total || 0;
    document.getElementById('stat-downloaded').textContent = stats.downloaded || 0;
    document.getElementById('stat-failed').textContent = stats.failed || 0;
    document.getElementById('stat-downloading').textContent = stats.downloading || 0;
    document.getElementById('stat-pending').textContent = stats.pending || 0;
}

// Load map data
function loadMapData(geojson) {
    vectorSource.clear();
    
    const features = new ol.format.GeoJSON().readFeatures(geojson, {
        featureProjection: 'EPSG:3857'
    });
    
    features.forEach(feature => {
        const id = feature.get('id') || feature.get('Id');
        if (id) {
            feature.setId(id);
        }
    });
    
    vectorSource.addFeatures(features);
    
    if (features.length > 0) {
        const extent = vectorSource.getExtent();
        if (extent && extent[0] !== Infinity && extent[1] !== Infinity) {
            map.getView().fit(extent, {
                padding: [50, 50, 50, 50],
                duration: 1000
            });
        }
    }
    
    applyFilters();
}

// Apply status filters
function applyFilters() {
    const selectedStatuses = Array.from(document.querySelectorAll('.status-filter:checked'))
        .map(cb => cb.value.toLowerCase());
    
    vectorSource.getFeatures().forEach(feature => {
        const props = feature.getProperties();
        const status = (props.status || props.downloadstatus || '').toLowerCase();
        const visible = selectedStatuses.some(s => 
            status.includes(s) || 
            (s === 'completed' && ['downloaded', 'success'].includes(status))
        );
        feature.setStyle(visible ? getFeatureStyle(feature) : new ol.style.Style({}));
    });
}

// Get filtered and sorted table data
function getFilteredData() {
    if (!currentData || !currentData.table_data) return [];
    
    let data = currentData.table_data.filter(row => {
        if (!searchQuery) return true;
        return Object.values(row).some(val => 
            String(val).toLowerCase().includes(searchQuery)
        );
    });
    
    if (sortColumn) {
        data.sort((a, b) => {
            let aVal = a[sortColumn] || '';
            let bVal = b[sortColumn] || '';
            
            if (typeof aVal === 'string') aVal = aVal.toLowerCase();
            if (typeof bVal === 'string') bVal = bVal.toLowerCase();
            
            if (aVal < bVal) return sortDirection === 'asc' ? -1 : 1;
            if (aVal > bVal) return sortDirection === 'asc' ? 1 : -1;
            return 0;
        });
    }
    
    return data;
}

// Render dynamic table header
function renderTableHead() {
    const thead = document.getElementById('table-head');
    if (!thead || !tableColumns.length) return;
    
    const headerRow = tableColumns.map(col => {
        const displayName = getDisplayColumnName(col);
        return `<th data-sort="${col}" onclick="sortTable('${col}')">${displayName} <i class="fas fa-sort"></i></th>`;
    }).join('');
    
    thead.innerHTML = `<tr>${headerRow}</tr>`;
}

// Sort table by column
function sortTable(column) {
    if (sortColumn === column) {
        sortDirection = sortDirection === 'asc' ? 'desc' : 'asc';
    } else {
        sortColumn = column;
        sortDirection = 'asc';
    }
    renderTable();
}

// Render table
function renderTable() {
    const tbody = document.getElementById('table-body');
    const filteredData = getFilteredData();
    
    if (filteredData.length === 0) {
        tbody.innerHTML = `<tr class="no-data"><td colspan="${tableColumns.length || 11}"><i class="fas fa-info-circle"></i> No data found</td></tr>`;
        updatePagination(0);
        return;
    }
    
    const start = (currentPage - 1) * rowsPerPage;
    const end = start + rowsPerPage;
    const pageData = filteredData.slice(start, end);
    
    tbody.innerHTML = pageData.map(row => {
        const rowId = row.Id || row.id || '';
        const cells = tableColumns.map(col => {
            const val = row[col] || '';
            
            // Special handling for tick columns
            if (col === 'MSI_L2A_Processed' || col === 'NDVI_Processed' || col === 'MSI_L2A_DB' || col === 'NDVI_DB') {
                return `<td class="tick-cell">${val === '✔' ? '<span class="tick">&#10004;</span>' : ''}</td>`;
            }
            
            // Date formatting
            if (col.toLowerCase().includes('date') || col === 'datetime') {
                return `<td>${formatDate(val)}</td>`;
            }
            
            // Clickable name
            if (col === 'Name' || col === 'collection') {
                return `<td><span class="table-name-link" onclick="event.stopPropagation();selectRow('${rowId}')">${truncateText(val)}</span></td>`;
            }
            
            // Status badge
            if (col === 'Download_Status' || col === 'downloadstatus') {
                return `<td><span class="status-badge status-${getStatusClass(val)}">${val}</span></td>`;
            }
            
            return `<td>${truncateText(val, 50)}</td>`;
        }).join('');
        
        return `<tr data-id="${rowId}" onclick="selectRow('${rowId}')">${cells}</tr>`;
    }).join('');
    
    updatePagination(filteredData.length);
}

// Update pagination
function updatePagination(totalRows) {
    const totalPages = Math.ceil(totalRows / rowsPerPage);
    document.getElementById('page-info').textContent = `Page ${currentPage} of ${totalPages || 1}`;
    document.getElementById('prev-page').disabled = currentPage === 1;
    document.getElementById('next-page').disabled = currentPage === totalPages || totalPages === 0;
}

// Select row and highlight on map
function selectRow(id) {
    if (!id) return;
    
    selectedFeatureId = id;
    
    document.querySelectorAll('#products-table tbody tr').forEach(tr => {
        tr.classList.remove('selected');
        if (tr.dataset.id === id) {
            tr.classList.add('selected');
            tr.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }
    });
    
    vectorSource.getFeatures().forEach(feature => {
        feature.changed();
    });
    
    const feature = vectorSource.getFeatureById(id);
    if (feature) {
        try {
            const geometry = feature.getGeometry();
            if (geometry) {
                const extent = geometry.getExtent();
                if (extent && extent[0] !== Infinity) {
                    map.getView().fit(extent, {
                        padding: [100, 100, 100, 100],
                        duration: 1000,
                        maxZoom: 10
                    });
                }
            }
        } catch (error) {
            console.error('Error zooming to feature:', error);
        }
    }
}

// Highlight feature on map
function highlightFeature(feature) {
    if (!feature) return;
    const id = feature.getId();
    if (id) {
        selectRow(id);
    }
}

// Show popup on map
function showPopup(feature, coordinate) {
    if (!feature) return;
    
    const props = feature.getProperties();
    
    const content = `
        <div class="popup-content">
            <h4>${truncateText(props.name || props.id || 'Item')}</h4>
            <p><strong>Status:</strong> <span class="status-badge status-${getStatusClass(props.status || props.downloadstatus)}">${props.status || props.downloadstatus || 'Unknown'}</span></p>
            ${props.content_length ? `<p><strong>Size:</strong> ${(props.content_length / (1024**3)).toFixed(2)} GB</p>` : ''}
            ${props.satellite ? `<p><strong>Satellite:</strong> ${props.satellite}</p>` : ''}
            ${props.sensor ? `<p><strong>Sensor:</strong> ${props.sensor}</p>` : ''}
            ${props.error_message ? `<p><strong>Error:</strong> ${truncateText(props.error_message, 100)}</p>` : ''}
        </div>
    `;
    
    const popup = document.createElement('div');
    popup.className = 'ol-popup';
    popup.innerHTML = `<a href="#" class="ol-popup-closer">×</a>${content}`;
    
    const overlay = new ol.Overlay({
        element: popup,
        positioning: 'bottom-center',
        stopEvent: false,
        offset: [0, -10]
    });
    
    map.addOverlay(overlay);
    overlay.setPosition(coordinate);
    
    popup.querySelector('.ol-popup-closer').onclick = function() {
        overlay.setPosition(undefined);
        return false;
    };
}

// Utility functions
function getStatusClass(status) {
    if (!status) return 'pending';
    status = status.toLowerCase();
    if (['completed', 'downloaded', 'success'].includes(status)) return 'completed';
    if (status === 'failed') return 'failed';
    if (status === 'downloading') return 'downloading';
    return 'pending';
}

function formatDate(dateStr) {
    if (!dateStr || dateStr === 'N/A' || dateStr === '') return '-';
    try {
        const date = new Date(dateStr);
        return date.toLocaleString();
    } catch {
        return dateStr;
    }
}

function truncateText(text, maxLength = 50) {
    if (!text) return '-';
    text = String(text);
    return text.length > maxLength ? text.substring(0, maxLength) + '...' : text;
}

function showLoading(show) {
    document.getElementById('loading-overlay').style.display = show ? 'flex' : 'none';
}

function exportToCSV() {
    if (!currentData || !currentData.table_data) {
        alert('No data to export');
        return;
    }
    
    const data = getFilteredData();
    let csv = tableColumns.join(',') + '\n';
    
    data.forEach(row => {
        const values = tableColumns.map(col => {
            let val = row[col] || '';
            val = String(val).replace(/"/g, '""');
            return `"${val}"`;
        });
        csv += values.join(',') + '\n';
    });
    
    const blob = new Blob([csv], { type: 'text/csv' });
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${selectedSatellite}_data_${new Date().toISOString().split('T')[0]}.csv`;
    a.click();
    window.URL.revokeObjectURL(url);
}

// ===== TAB AND CHART FUNCTIONS =====

// Setup tabs
function setupTabs() {
    const tabBtns = document.querySelectorAll('.tab-btn');
    const tabContents = document.querySelectorAll('.tab-content');
    
    if (!tabBtns.length) return; // Skip if no tabs exist
    
    tabBtns.forEach(btn => {
        btn.addEventListener('click', function() {
            const targetTab = this.dataset.tab;
            
            // Remove active class from all
            tabBtns.forEach(b => b.classList.remove('active'));
            tabContents.forEach(c => c.classList.remove('active'));
            
            // Add active class
            this.classList.add('active');
            document.getElementById(targetTab).classList.add('active');
            
            // Redraw map if switching to map tab
            if (targetTab === 'map-tab' && map) {
                setTimeout(() => map.updateSize(), 100);
            }
            
            // Render chart if switching to chart tab and data exists
            if (targetTab === 'chart-tab' && currentChartData) {
                renderChart(currentChartData);
            }
        });
    });
}

// ✅ ADDED: Setup chart filters
function setupChartFilters() {
    const chartFilters = document.querySelectorAll('.chart-filter');
    if (!chartFilters.length) return; // Skip if no chart filters
    
    chartFilters.forEach(checkbox => {
        checkbox.addEventListener('change', function() {
            if (currentChartData) {
                renderChart(currentChartData);
            }
        });
    });
}

// ✅ FIXED: Fetch chart data (optional, won't break main search)
function fetchChartData(fromDate, toDate) {
    // Only fetch if chart tab exists
    if (!document.getElementById('chart-tab')) {
        return;
    }
    
    fetch(`${API_BASE}/api/chart_data`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            satellite_type: selectedSatellite,
            from_date: fromDate,
            to_date: toDate
        })
    })
    .then(response => {
        if (!response.ok) {
            console.warn('Chart data endpoint not available yet');
            return null;
        }
        return response.json();
    })
    .then(data => {
        if (data && data.chart_data) {
            currentChartData = data.chart_data;
            // Only render if chart tab is active
            const chartTab = document.getElementById('chart-tab');
            if (chartTab && chartTab.classList.contains('active')) {
                renderChart(currentChartData);
            }
        }
    })
    .catch(error => {
        console.warn('Chart data not available (optional feature):', error);
    });
}

// // Render chart
// function renderChart(chartData) {
//     if (!chartData || chartData.length === 0) {
//         console.warn('No chart data available');
//         return;
//     }
    
//     const canvas = document.getElementById('statsChart');
//     if (!canvas) {
//         console.warn('Chart canvas not found');
//         return;
//     }
    
//     // Check if Chart.js is loaded
//     if (typeof Chart === 'undefined') {
//         console.error('Chart.js library not loaded');
//         return;
//     }
    
//     const ctx = canvas.getContext('2d');
    
//     // Get selected filters (with safe defaults)
//     const downloadedCheckbox = document.querySelector('.chart-filter[value="downloaded"]');
//     const processedCheckbox = document.querySelector('.chart-filter[value="processed"]');
//     const databaseCheckbox = document.querySelector('.chart-filter[value="database"]');
    
//     const showDownloaded = downloadedCheckbox ? downloadedCheckbox.checked : true;
//     const showProcessed = processedCheckbox ? processedCheckbox.checked : true;
//     const showDatabase = databaseCheckbox ? databaseCheckbox.checked : true;
    
//     // Prepare data
//     const labels = chartData.map(d => d.date);
//     const datasets = [];
    
//     if (showDownloaded) {
//         datasets.push({
//             label: 'Downloaded',
//             data: chartData.map(d => d.downloaded || 0),
//             borderColor: '#10b981',
//             backgroundColor: 'rgba(16, 185, 129, 0.1)',
//             borderWidth: 3,
//             tension: 0.4,
//             fill: true
//         });
//     }
    
//     if (showProcessed && selectedSatellite === 'SENTINEL-2') {
//         datasets.push({
//             label: 'Processed (MSI)',
//             data: chartData.map(d => d.processed_msi || 0),
//             borderColor: '#3b82f6',
//             backgroundColor: 'rgba(59, 130, 246, 0.1)',
//             borderWidth: 3,
//             tension: 0.4,
//             fill: true
//         });
        
//         datasets.push({
//             label: 'Processed (NDVI)',
//             data: chartData.map(d => d.processed_ndvi || 0),
//             borderColor: '#8b5cf6',
//             backgroundColor: 'rgba(139, 92, 246, 0.1)',
//             borderWidth: 3,
//             tension: 0.4,
//             fill: true
//         });
//     }
    
//     if (showDatabase && selectedSatellite === 'SENTINEL-2') {
//         datasets.push({
//             label: 'Database (MSI)',
//             data: chartData.map(d => d.db_msi || 0),
//             borderColor: '#f59e0b',
//             backgroundColor: 'rgba(245, 158, 11, 0.1)',
//             borderWidth: 3,
//             tension: 0.4,
//             fill: true
//         });
        
//         datasets.push({
//             label: 'Database (NDVI)',
//             data: chartData.map(d => d.db_ndvi || 0),
//             borderColor: '#ef4444',
//             backgroundColor: 'rgba(239, 68, 68, 0.1)',
//             borderWidth: 3,
//             tension: 0.4,
//             fill: true
//         });
//     }
    
//     // Destroy existing chart
//     if (statsChart) {
//         statsChart.destroy();
//     }
    
//     // Create new chart
//     statsChart = new Chart(ctx, {
//         type: 'line',
//         data: {
//             labels: labels,
//             datasets: datasets
//         },
//         options: {
//             responsive: true,
//             maintainAspectRatio: false,
//             plugins: {
//                 legend: {
//                     display: true,
//                     position: 'top',
//                     labels: {
//                         usePointStyle: true,
//                         padding: 15,
//                         font: {
//                             size: 12,
//                             weight: '600'
//                         }
//                     }
//                 },
//                 tooltip: {
//                     mode: 'index',
//                     intersect: false,
//                     backgroundColor: 'rgba(0, 0, 0, 0.8)',
//                     padding: 12,
//                     titleFont: {
//                         size: 14,
//                         weight: 'bold'
//                     },
//                     bodyFont: {
//                         size: 13
//                     }
//                 }
//             },
//             scales: {
//                 x: {
//                     display: true,
//                     title: {
//                         display: true,
//                         text: 'Date',
//                         font: {
//                             size: 14,
//                             weight: 'bold'
//                         }
//                     },
//                     grid: {
//                         display: false
//                     }
//                 },
//                 y: {
//                     display: true,
//                     title: {
//                         display: true,
//                         text: 'Count',
//                         font: {
//                             size: 14,
//                             weight: 'bold'
//                         }
//                     },
//                     beginAtZero: true,
//                     ticks: {
//                         stepSize: 1
//                     }
//                 }
//             }
//         }
//     });
// }



function renderChart(chartData) {
    if (!chartData || chartData.length === 0) {
        console.warn('No chart data available');
        return;
    }
    
    const canvas = document.getElementById('statsChart');
    if (!canvas) {
        console.warn('Chart canvas not found');
        return;
    }
    
    // Check if Chart.js is loaded
    if (typeof Chart === 'undefined') {
        console.error('Chart.js library not loaded');
        return;
    }
    
    const ctx = canvas.getContext('2d');
    
    // Get selected filters (with safe defaults)
    const downloadedCheckbox = document.querySelector('.chart-filter[value="downloaded"]');
    const processedCheckbox = document.querySelector('.chart-filter[value="processed"]');
    const databaseCheckbox = document.querySelector('.chart-filter[value="database"]');
    
    const showDownloaded = downloadedCheckbox ? downloadedCheckbox.checked : true;
    const showProcessed = processedCheckbox ? processedCheckbox.checked : true;
    const showDatabase = databaseCheckbox ? databaseCheckbox.checked : true;
    
    // Prepare data
    const labels = chartData.map(d => d.date);
    const datasets = [];
    
    if (showDownloaded) {
        datasets.push({
            label: 'Downloaded',
            data: chartData.map(d => d.downloaded || 0),
            backgroundColor: 'rgba(16, 185, 129, 0.7)',
            borderColor: '#10b981',
            borderWidth: 2
        });
    }
    
    if (showProcessed && selectedSatellite === 'SENTINEL-2') {
        datasets.push({
            label: 'Processed (MSI)',
            data: chartData.map(d => d.processed_msi || 0),
            backgroundColor: 'rgba(59, 130, 246, 0.7)',
            borderColor: '#3b82f6',
            borderWidth: 2
        });
        
        datasets.push({
            label: 'Processed (NDVI)',
            data: chartData.map(d => d.processed_ndvi || 0),
            backgroundColor: 'rgba(139, 92, 246, 0.7)',
            borderColor: '#8b5cf6',
            borderWidth: 2
        });
    }
    
    if (showDatabase && selectedSatellite === 'SENTINEL-2') {
        datasets.push({
            label: 'Database (MSI)',
            data: chartData.map(d => d.db_msi || 0),
            backgroundColor: 'rgba(245, 158, 11, 0.7)',
            borderColor: '#f59e0b',
            borderWidth: 2
        });
        
        datasets.push({
            label: 'Database (NDVI)',
            data: chartData.map(d => d.db_ndvi || 0),
            backgroundColor: 'rgba(239, 68, 68, 0.7)',
            borderColor: '#ef4444',
            borderWidth: 2
        });
    }
    
    // Destroy existing chart
    if (statsChart) {
        statsChart.destroy();
    }
    
    // ✅ CHANGED: type from 'line' to 'bar'
    statsChart = new Chart(ctx, {
        type: 'bar',  // ✅ Changed to bar chart
        data: {
            labels: labels,
            datasets: datasets
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: {
                    display: true,
                    position: 'top',
                    labels: {
                        usePointStyle: true,
                        padding: 15,
                        font: {
                            size: 12,
                            weight: '600'
                        }
                    }
                },
                tooltip: {
                    mode: 'index',
                    intersect: false,
                    backgroundColor: 'rgba(0, 0, 0, 0.8)',
                    padding: 12,
                    titleFont: {
                        size: 14,
                        weight: 'bold'
                    },
                    bodyFont: {
                        size: 13
                    }
                }
            },
            scales: {
                x: {
                    display: true,
                    title: {
                        display: true,
                        text: 'Date',
                        font: {
                            size: 14,
                            weight: 'bold'
                        }
                    },
                    grid: {
                        display: false
                    }
                },
                y: {
                    display: true,
                    title: {
                        display: true,
                        text: 'Count',
                        font: {
                            size: 14,
                            weight: 'bold'
                        }
                    },
                    beginAtZero: true,
                    ticks: {
                        stepSize: 1,
                        precision: 0  // No decimals
                    }
                }
            },
            // ✅ Bar chart specific options
            barPercentage: 0.8,
            categoryPercentage: 0.9
        }
    });
}
