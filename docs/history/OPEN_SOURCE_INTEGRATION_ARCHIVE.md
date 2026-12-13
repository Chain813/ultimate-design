> **[历史归档文档]** 本文档为早期版本工程快照，仅作历史溯源参考，不再代表当前 `v7.2.1+` 平台现状。请前往 [项目主页](../../README.md) 与 [全平台文档中心](../README.md) 查看最新文档。

# 开源项目集成指南

本文档介绍可以集成到 UltimateDESIGN 项目中的 GitHub 开源项目，用于增强数据获取和分析能力。

---

## 一、街景分析类

### 1. GVI-Toolbox (绿视率计算)
- **GitHub**: 搜索 "green view index street view"
- **功能**: 从街景图像计算绿视率 (GVI)
- **集成方式**:
```bash
pip install semantic-segmentation
# 或使用 DeepLabV3+
```

### 2. Mapillary (街景数据源)
- **GitHub**: mapillary/mapillary_tools
- **功能**: 获取免费街景图像
- **文档**: https://www.mapillary.com/developer
- **集成代码**:
```python
import requests

def get_mapillary_images(lat, lng, radius=100):
    """从 Mapillary 获取街景图像"""
    url = "https://graph.mapillary.com/images"
    params = {
        "bbox": f"{lng-0.001},{lat-0.001},{lng+0.001},{lat+0.001}",
        "limit": 4,
        "access_token": "your_token"
    }
    resp = requests.get(url, params=params).json()
    return [img["thumb_1024_url"] for img in resp["data"]]
```

---

## 二、建筑分析类

### 1. Microsoft Building Footprints
- **GitHub**: microsoft/USBuildingFootprints
- **功能**: 全球建筑轮廓数据
- **数据下载**: https://github.com/Microsoft/USBuildingFootprints

### 2. OSMnx (OpenStreetMap 数据)
- **GitHub**: gboeing/osmnx
- **功能**: 从 OSM 获取道路、建筑、设施数据
- **安装**:
```bash
pip install osmnx
```
- **使用示例**:
```python
import osmnx as ox

# 获取研究区域的建筑
buildings = ox.geometries_from_place(
    "长春市宽城区",
    tags={"building": True}
)

# 获取道路网络
G = ox.graph_from_place("长春市宽城区", network_type="drive")

# 保存为 GeoJSON
buildings.to_file("buildings.geojson", driver="GeoJSON")
```

---

## 三、空间分析类

### 1. Momepy (城市形态分析)
- **GitHub**: pysal/momepy
- **功能**: 城市形态指标计算
- **安装**:
```bash
pip install momepy
```
- **使用示例**:
```python
import momepy
import geopandas as gpd

# 加载建筑数据
buildings = gpd.read_file("data/shp/Building_Footprints.geojson")

# 计算形态指标
buildings["area"] = buildings.geometry.area
buildings["perimeter"] = buildings.geometry.length
buildings["compactness"] = 4 * 3.14159 * buildings["area"] / buildings["perimeter"]**2

# 计算建筑密度
density = momepy.Density(buildings, "area")
```

### 2. Pandana (可达性分析)
- **GitHub**: UDST/pandana
- **功能**: 网络可达性分析
- **安装**:
```bash
pip install pandana
```

### 3. PySAL (空间统计)
- **GitHub**: pysal/pysal
- **功能**: 空间统计分析
- **安装**:
```bash
pip install pysal
```

---

## 四、遥感数据类

### 1. Rasterio (栅格数据)
- **GitHub**: rasterio/rasterio
- **功能**: 读写栅格数据 (GeoTIFF)
- **安装**:
```bash
pip install rasterio
```

### 2. Solaris (遥感分析)
- **GitHub**: CosmiQ/solaris
- **功能**: 卫星影像分析
- **安装**:
```bash
pip install solaris
```

### 3. TorchGeo (深度学习遥感)
- **GitHub**: microsoft/torchgeo
- **功能**: PyTorch 地理空间数据处理
- **安装**:
```bash
pip install torchgeo
```

---

## 五、可视化类

### 1. Leafmap (交互式地图)
- **GitHub**: opengeos/leafmap
- **功能**: 快速创建交互式地图
- **安装**:
```bash
pip install leafmap
```
- **使用示例**:
```python
import leafmap

# 创建地图
m = leafmap.Map(center=[43.89, 125.34], zoom=14)

# 添加 GeoJSON
m.add_geojson("data/shp/Boundary_Scope.geojson", name="研究范围")

# 添加矢量瓦片
m.add_basemap("CartoDB.DarkMatter")

m
```

### 2. Kepler.gl (大规模可视化)
- **GitHub**: keplergl/kepler.gl
- **功能**: 大规模地理数据可视化
- **安装**:
```bash
pip install keplergl
```

### 3. PyDeck (3D 可视化)
- **GitHub**: deck.gl/pydeck
- **功能**: 3D 地图可视化
- **安装**:
```bash
pip install pydeck
```

---

## 六、数据获取类

### 1. Geocoder (地理编码)
- **GitHub**: DenisCarriere/geocoder
- **功能**: 多平台地理编码
- **安装**:
```bash
pip install geocoder
```
- **使用示例**:
```python
import geocoder

# 高德地理编码
g = geocoder.gaode("长春市宽城区", key="your_key")
print(g.latlng)  # [43.89, 125.34]

# 百度地理编码
g = geocoder.baidu("长春市宽城区", key="your_key")
print(g.latlng)
```

### 2. Overpy (Overpass API)
- **GitHub**: DinoTools/overpy
- **功能**: 查询 OpenStreetMap 数据
- **安装**:
```bash
pip install overpy
```
- **使用示例**:
```python
import overpy

api = overpy.Overpass()

# 查询公交站
result = api.query("""
    node["highway"="bus_stop"](43.89,125.33,43.91,125.35);
    out body;
""")

for node in result.nodes:
    print(f"{node.tags.get('name', 'Unknown')}: {node.lat}, {node.lon}")
```

---

## 七、推荐集成清单

| 优先级 | 项目 | 用途 | 安装命令 |
|--------|------|------|----------|
| P0 | OSMnx | OSM 数据获取 | `pip install osmnx` |
| P0 | Geocoder | 地理编码 | `pip install geocoder` |
| P1 | Momepy | 城市形态分析 | `pip install momepy` |
| P1 | Leafmap | 交互式地图 | `pip install leafmap` |
| P1 | Rasterio | 栅格数据处理 | `pip install rasterio` |
| P2 | Pandana | 可达性分析 | `pip install pandana` |
| P2 | PySAL | 空间统计 | `pip install pysal` |
| P2 | PyDeck | 3D 可视化 | `pip install pydeck` |

---

## 八、快速安装脚本

```bash
# 安装所有推荐的开源项目
pip install osmnx geocoder momepy leafmap rasterio pandana pysal pydeck

# 或使用 requirements.txt
echo "
osmnx>=1.0
geocoder>=1.38
momepy>=0.6
leafmap>=0.30
rasterio>=1.3
pandana>=0.7
pysal>=23.0
pydeck>=0.8
" >> requirements_gis.txt

pip install -r requirements_gis.txt
```

---

## 九、集成示例

### 使用 OSMnx 获取完整数据

```python
import osmnx as ox
import geopandas as gpd

# 1. 获取研究范围
place = "宽城区, 长春市, 吉林省, 中国"

# 2. 获取建筑
buildings = ox.geometries_from_place(place, tags={"building": True})
buildings.to_file("data/shp/Building_Footprints.geojson", driver="GeoJSON")

# 3. 获取道路
G = ox.graph_from_place(place, network_type="drive")
edges = ox.graph_to_gdfs(G, nodes=False)
edges.to_file("data/shp/Road_Network.geojson", driver="GeoJSON")

# 4. 获取 POI
pois = ox.geometries_from_place(place, tags={
    "amenity": True,
    "shop": True,
    "tourism": True
})
pois.to_file("data/POI_OSM.geojson", driver="GeoJSON")

# 5. 获取绿地
green = ox.geometries_from_place(place, tags={
    "leisure": ["park", "garden"],
    "landuse": ["grass", "forest"]
})
green.to_file("data/shp/Green_Spaces.geojson", driver="GeoJSON")

print("数据获取完成!")
```

---

## 十、注意事项

1. **API 限制**: 大多数 API 有调用频率限制，注意控制请求速度
2. **数据许可**: 注意开源数据的使用许可 (ODbL, CC-BY 等)
3. **坐标系**: 确保所有数据使用 WGS84 (EPSG:4326)
4. **数据质量**: 开源数据可能不完整，需要人工核实
5. **更新频率**: OSM 数据持续更新，定期同步
