"""Generate the Grafana dashboards in config/grafana/dashboards/.

Run after editing: python3 tools/dashboards.py
The JSON files are committed; CI checks that they match this script.
"""
import json
import pathlib

OUT = pathlib.Path(__file__).resolve().parent.parent / "config" / "grafana" / "dashboards"

# ---------------------------------------------------------------- Traffic --
COLORS = {
 "exposed": "text", "crowdsec_ban": "#8e1b1b",
 "visit": "#3fa9f5", "bot": "#8a8f98", "web_probe": "#f5b400", "proxy": "#1fc7a6",
 "command": "#ff4d8d", "download_link": "#ff2d2d", "ssh_login": "#4caf50",
 "ssh_bruteforce": "#ff7a1a", "ssh_silent": "#5c6370", "ssh_garbage": "#a98bf2", "ssh_banned": "#b71c1c",
}
DS = {"type": "loki", "uid": "loki"}
SEL = '{job=~"web|ssh|fail2ban|crowdsec", category=~"$category", country=~"$country"}'
def color_overrides(field_by_name=None):
  out=[]
  for c,col in COLORS.items():
    m={"id":"byName","options":c} if field_by_name is None else {"id":"byName","options":field_by_name.format(c)}
    out.append({"matcher":m,"properties":[{"id":"color","value":{"mode":"fixed","fixedColor":col}}]})
  return out
cat_mappings=[{"type":"value","options":{c:{"color":col,"index":i} for i,(c,col) in enumerate(COLORS.items())}}]
panels=[]
refs=[chr(ord("A")+i) for i in range(len(COLORS))]
geo_targets=[]; geo_layers=[]
# Every layer's query returns a series even without events ("or vector(0)",
# dropped again by the filterByValue transformation below): Grafana gives a layer whose filter matches
# no frame the first query's data instead, which drew visits in the colour
# of an empty category.
# Markers at the same place overlap: draw the most serious category last,
# so it is the one on top. Hovering a point lists every category there.
DRAW_ORDER=["visit","bot","ssh_silent","ssh_garbage","web_probe","proxy","ssh_bruteforce",
            "ssh_login","ssh_banned","crowdsec_ban","command","download_link","exposed"]
assert sorted(DRAW_ORDER)==sorted(COLORS)
for ref,c in zip(refs,DRAW_ORDER):
  # The land on the map is dark in either theme: keep "exposed" white there.
  col="#ffffff" if COLORS[c]=="text" else COLORS[c]
  geo_targets.append({"refId":ref,"datasource":DS,"queryType":"instant","editorMode":"code",
    "expr":'sum by (lat, lon, country, city, org, category) (count_over_time({job=~"web|ssh|fail2ban|crowdsec", category="%s", category=~"$category", country=~"$country"} | lat != "" [$__range])) or label_replace(label_replace(vector(0), "lat", "none", "", ""), "lon", "none", "", "")' % c})
  geo_layers.append({"type":"markers","name":c,"tooltip":True,"filterData":{"id":"byRefId","options":ref},
    "location":{"mode":"coords","latitude":"lat","longitude":"lon"},
    "config":{"showLegend":False,
      "style":{"size":{"field":"requests","min":5,"max":20,"fixed":6},
        "color":{"fixed":col},"opacity":0.9,
        "symbol":{"mode":"fixed","fixed":"img/icons/marker/square.svg"},
        }}})
panels.append({
 "id":1,"type":"geomap","title":"Where requests come from","datasource":DS,
 "gridPos":{"x":0,"y":0,"w":24,"h":15},
 "targets":geo_targets,
 "transformations":[
   {"id":"labelsToFields","options":{"mode":"columns"}},
   {"id":"convertFieldType","options":{"conversions":[
      {"targetField":"lat","destinationType":"number"},{"targetField":"lon","destinationType":"number"}]}},
   {"id":"organize","options":{"renameByName":{"Value":"requests"}}},
   # Drop the empty "or vector(0)" rows (no lat): Grafana would draw them at 0,0.
   {"id":"filterByValue","options":{"type":"exclude","match":"any","filters":[
      {"fieldName":"lat","config":{"id":"isNull","options":{}}}]}}],
 "fieldConfig":{"defaults":{},"overrides":[]},
 "options":{
   "view":{"id":"coords","lat":30,"lon":10,"zoom":1.8,"allLayers":True},
   "controls":{"showZoom":True,"mouseWheelZoom":True,"showAttribution":True,"showScale":False,"showMeasure":False},
   "tooltip":{"mode":"details"},
   "basemap":{"type":"geojson","name":"Countries","tooltip":False,"config":{
      "src":"public/maps/countries.geojson","rules":[],
      "style":{"color":{"fixed":"#1d3a2a"},"opacity":0.9,"lineWidth":0}}},
   # Dashed country outlines (config/grafana/maps, from tools/borders.py).
   "layers":[{"type":"geojson","name":"Borders","tooltip":False,"config":{
      "src":"public/maps/trafficmap-borders.geojson","rules":[],
      "style":{"color":{"fixed":"#6f9a7d"},"opacity":0.8,"lineWidth":1}}}]+geo_layers}
})
panels.append({
 "id":2,"type":"timeseries","title":"When and what","datasource":DS,
 "gridPos":{"x":0,"y":15,"w":24,"h":9},
 "targets":[{"refId":"A","datasource":DS,"queryType":"range","editorMode":"code","legendFormat":"{{category}}",
   "expr":f'sum by (category) (count_over_time({SEL} [$__interval]))'}],
 "interval":"5m",
 "fieldConfig":{"defaults":{"custom":{"drawStyle":"bars","fillOpacity":90,"lineWidth":0,
     "stacking":{"mode":"normal","group":"A"},"barAlignment":0,"showPoints":"never"},
     "color":{"mode":"palette-classic"},"unit":"short","decimals":0},
   "overrides":color_overrides()},
 "options":{"legend":{"showLegend":True,"displayMode":"list","placement":"bottom","calcs":["sum"]},
   "tooltip":{"mode":"multi","sort":"desc"}}
})
panels.append({
 "id":3,"type":"table","title":"Who: sources by number of events","datasource":DS,
 "gridPos":{"x":0,"y":24,"w":24,"h":10},
 "targets":[{"refId":"A","datasource":DS,"queryType":"instant","editorMode":"code",
   "expr":f'topk(200, sum by (ip, country, city, org, category) (count_over_time({SEL} [$__range])))'}],
 "transformations":[
   {"id":"labelsToFields","options":{"mode":"columns"}},{"id":"merge","options":{}},
   {"id":"organize","options":{"excludeByName":{"Time":True},
     "indexByName":{"ip":0,"country":1,"city":2,"org":3,"category":4,"Value":5,"Value #A":5},
     "renameByName":{"Value":"events","Value #A":"events","org":"network"}}},
   {"id":"sortBy","options":{"sort":[{"field":"events","desc":True}]}}],
 "fieldConfig":{"defaults":{"custom":{"filterable":True,"cellOptions":{"type":"auto"}}},
   "overrides":[{"matcher":{"id":"byName","options":"category"},"properties":[
     {"id":"mappings","value":cat_mappings},{"id":"custom.cellOptions","value":{"type":"color-text"}}]}]},
 "options":{"showHeader":True,"cellHeight":"sm"}
})
panels.append({
 "id":4,"type":"table","title":"Web requests","datasource":DS,
 "gridPos":{"x":0,"y":34,"w":24,"h":12},
 "targets":[{"refId":"A","datasource":DS,"queryType":"range","editorMode":"code","maxLines":1000,
   "expr":'{job="web", category=~"$category", country=~"$country"} | json method="request.method", uri="request.uri", status="status", size="size", duration="duration", ua="request.headers[\\"User-Agent\\"][0]" | line_format "{{.method}} {{.uri}}"'}],
 "transformations":[
   {"id":"extractFields","options":{"source":"labels","format":"json","replace":False,"keepTime":False}},
   {"id":"organize","options":{
     "excludeByName":{"Line":True,"__error__":True,"id":True,"tsNs":True,"labels":True,"labelTypes":True,"job":True,"filename":True,
        "service_name":True,"detected_level":True,"route":True,"lat":True,"lon":True,"asn":True,"country_name":True},
     "indexByName":{"Time":0,"ip":1,"country":2,"city":3,"org":4,"category":5,"method":6,"uri":7,"status":8,"size":9,"duration":10,"ua":11},
     "renameByName":{"Time":"when","org":"network","size":"bytes","duration":"seconds","ua":"user agent"}}},
   {"id":"convertFieldType","options":{"conversions":[{"targetField":"bytes","destinationType":"number"},
     {"targetField":"seconds","destinationType":"number"}]}}],
 "fieldConfig":{"defaults":{"custom":{"filterable":True}},
   "overrides":[
     {"matcher":{"id":"byName","options":"category"},"properties":[{"id":"mappings","value":cat_mappings},{"id":"custom.cellOptions","value":{"type":"color-text"}}]},
     {"matcher":{"id":"byName","options":"bytes"},"properties":[{"id":"unit","value":"bytes"}]},
     {"matcher":{"id":"byName","options":"when"},"properties":[{"id":"custom.width","value":160}]},
     {"matcher":{"id":"byName","options":"ip"},"properties":[{"id":"custom.width","value":130}]},
     {"matcher":{"id":"byName","options":"country"},"properties":[{"id":"custom.width","value":70}]},
     {"matcher":{"id":"byName","options":"city"},"properties":[{"id":"custom.width","value":110}]},
     {"matcher":{"id":"byName","options":"network"},"properties":[{"id":"custom.width","value":160}]},
     {"matcher":{"id":"byName","options":"category"},"properties":[{"id":"custom.width","value":110}]},
     {"matcher":{"id":"byName","options":"method"},"properties":[{"id":"custom.width","value":70}]},
     {"matcher":{"id":"byName","options":"status"},"properties":[{"id":"custom.width","value":60}]},
     {"matcher":{"id":"byName","options":"bytes"},"properties":[{"id":"custom.width","value":80}]},
     {"matcher":{"id":"byName","options":"seconds"},"properties":[{"id":"custom.width","value":70}]},
     {"matcher":{"id":"byName","options":"seconds"},"properties":[{"id":"unit","value":"s"},{"id":"decimals","value":2}]}]},
 "options":{"showHeader":True,"cellHeight":"sm","sortBy":[{"displayName":"when","desc":True}]}
})
panels.append({
 "id":5,"type":"logs","title":"SSH, fail2ban and CrowdSec","datasource":DS,
 "gridPos":{"x":0,"y":46,"w":24,"h":10},
 "targets":[{"refId":"A","datasource":DS,"queryType":"range","editorMode":"code",
   "expr":'{job=~"ssh|fail2ban|crowdsec", category=~"$category", country=~"$country"}'}],
 "options":{"showTime":True,"wrapLogMessage":True,"sortOrder":"Descending","enableLogDetails":True,"dedupStrategy":"none"}
})
panels.append({
 "id":6,"type":"text","title":"","gridPos":{"x":0,"y":56,"w":24,"h":2},
 "options":{"mode":"markdown","content":"IP geolocation by [DB-IP](https://db-ip.com), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Places and networks are approximate. Ordinary visits and bots are kept 7 days with the address shortened to its network; attacks and SSH 30 days. Everything stays on this server."}
})
WEB='{job="web", category=~"visit|bot", country=~"$country"} | route != ""'
perf_panels=[]
perf_panels.append({"id":7,"type":"row","title":"Performance (visits and bots only)","collapsed":False,"gridPos":{"x":0,"y":0,"w":24,"h":1},"panels":[]})
perf_panels.append({
 "id":8,"type":"timeseries","title":"Requests per second","datasource":DS,"interval":"1m",
 "gridPos":{"x":0,"y":0,"w":12,"h":9},
 "targets":[{"refId":"A","datasource":DS,"queryType":"range","editorMode":"code","legendFormat":"{{class}}xx",
   "expr":'sum by (class) (rate(%s | regexp "\\"status\\":(?P<class>[0-9])" | class != "" [$__interval]))' % WEB}],
 "fieldConfig":{"defaults":{"unit":"reqps","custom":{"drawStyle":"line","fillOpacity":10,"lineWidth":1,"showPoints":"never"},"color":{"mode":"palette-classic"}},
   "overrides":[{"matcher":{"id":"byName","options":n},"properties":[{"id":"color","value":{"mode":"fixed","fixedColor":c}}]} for n,c in [("2xx","#4caf50"),("3xx","#3fa9f5"),("4xx","#f5b400"),("5xx","#ff2d2d")]]},
 "options":{"legend":{"showLegend":True,"displayMode":"list","placement":"bottom","calcs":["mean","max"]},"tooltip":{"mode":"multi","sort":"desc"}}
})
perf_panels.append({
 "id":9,"type":"timeseries","title":"Response time by endpoint (p95)","datasource":DS,
 "gridPos":{"x":12,"y":0,"w":12,"h":9},
 "targets":[{"refId":"A","datasource":DS,"queryType":"range","editorMode":"code","legendFormat":"{{route}}",
   "expr":'topk(10, quantile_over_time(0.95, %s | json duration="duration" | unwrap duration | __error__="" [$__interval]) by (route))' % WEB}],
 "interval":"5m",
 "fieldConfig":{"defaults":{"unit":"s","custom":{"drawStyle":"line","lineWidth":1,"showPoints":"auto","spanNulls":True},"color":{"mode":"palette-classic"}},"overrides":[]},
 "options":{"legend":{"showLegend":True,"displayMode":"table","placement":"right","calcs":["mean","max"],"sortBy":"Max","sortDesc":True},"tooltip":{"mode":"multi","sort":"desc"}}
})
q=lambda ref,expr:{"refId":ref,"datasource":DS,"queryType":"instant","editorMode":"code","expr":expr}
DUR='%s | json duration="duration" | unwrap duration | __error__="" [$__range]' % WEB
perf_panels.append({
 "id":10,"type":"table","title":"Endpoints","datasource":DS,
 "gridPos":{"x":0,"y":0,"w":24,"h":10},
 "targets":[
   q("A",'sum by (route) (count_over_time(%s [$__range]))' % WEB),
   q("B",'sum by (route) (rate(%s [$__range]))' % WEB),
   q("C",'quantile_over_time(0.5, %s) by (route)' % DUR),
   q("D",'quantile_over_time(0.95, %s) by (route)' % DUR),
   q("E",'max_over_time(%s) by (route)' % DUR),
   q("F",'sum by (route) (count_over_time(%s |~ "\\"status\\":5" [$__range]))' % WEB)],
 "transformations":[
   {"id":"labelsToFields","options":{"mode":"columns"}},
   {"id":"joinByField","options":{"byField":"route","mode":"outer"}},
   {"id":"organize","options":{"excludeByName":{"Time":True,"Time 1":True,"Time 2":True,"Time 3":True,"Time 4":True,"Time 5":True,"Time 6":True},
     "renameByName":{"Value #A":"requests","Value #B":"rps","Value #C":"p50","Value #D":"p95","Value #E":"max","Value #F":"5xx"},
     "indexByName":{"route":0,"Value #A":1,"Value #B":2,"Value #C":3,"Value #D":4,"Value #E":5,"Value #F":6}}},
   {"id":"sortBy","options":{"sort":[{"field":"requests","desc":True}]}}],
 "fieldConfig":{"defaults":{"custom":{"filterable":True}},"overrides":[
   {"matcher":{"id":"byRegexp","options":"p50|p95|max"},"properties":[{"id":"unit","value":"s"},{"id":"decimals","value":3},
     {"id":"custom.cellOptions","value":{"type":"color-text"}},
     {"id":"thresholds","value":{"mode":"absolute","steps":[{"color":"#4caf50","value":None},{"color":"#f5b400","value":0.5},{"color":"#ff2d2d","value":2}]}}]},
   {"matcher":{"id":"byName","options":"rps"},"properties":[{"id":"unit","value":"reqps"},{"id":"decimals","value":3}]},
   {"matcher":{"id":"byName","options":"5xx"},"properties":[{"id":"noValue","value":"0"}]}]},
 "options":{"showHeader":True,"cellHeight":"sm"}
})

# ------------------------------------------------------------ key numbers --
KPIS = [
 (20, "Exposed files", 'category="exposed"', [{"color":"#4caf50","value":None},{"color":"#ff2d2d","value":1}],
  "A secret, repository or backup path answered with 2xx and not as an HTML page. Open the table below and check each one."),
 (21, "Web attacks", 'category=~"web_probe|proxy|command|download_link"', [{"color":"#f5b400","value":None}], ""),
 (22, "SSH attempts", 'category=~"ssh_bruteforce|ssh_silent|ssh_garbage"', [{"color":"#ff7a1a","value":None}], ""),
 (23, "Banned", 'category=~"ssh_banned|crowdsec_ban"', [{"color":"#b71c1c","value":None}], "fail2ban and CrowdSec bans"),
 (24, "SSH logins", 'category="ssh_login"', [{"color":"#4caf50","value":None}], "Successful logins. Check you know each one."),
 (25, "Visits", 'category="visit"', [{"color":"#3fa9f5","value":None}], ""),
]
kpi_panels=[]
for i,(pid,title,sel,steps,desc) in enumerate(KPIS):
  kpi_panels.append({"id":pid,"type":"stat","title":title,"description":desc,"datasource":DS,
   "gridPos":{"x":i*4,"y":0,"w":4,"h":4},
   "targets":[{"refId":"A","datasource":DS,"queryType":"instant","editorMode":"code",
     "expr":'sum(count_over_time({job=~"web|ssh|fail2ban|crowdsec", %s, country=~"$country"} [$__range])) or vector(0)' % sel}],
   "fieldConfig":{"defaults":{"unit":"short","decimals":0,"color":{"mode":"thresholds"},
     "thresholds":{"mode":"absolute","steps":steps}},"overrides":[]},
   "options":{"reduceOptions":{"calcs":["lastNotNull"],"fields":"","values":False},"colorMode":"value",
     "graphMode":"none","textMode":"value","justifyMode":"center"}})
kpi_panels.append({
 "id":26,"type":"table","title":"Exposed files: a secret path was served","datasource":DS,
 "description":"Each row is a request for a secret, repository or backup path that got a 2xx answer that was not an HTML page. Remove the file from the web root and rotate any secret it held.",
 "gridPos":{"x":0,"y":0,"w":24,"h":8},
 "targets":[{"refId":"A","datasource":DS,"queryType":"range","editorMode":"code","maxLines":200,
   "expr":'{job="web", category="exposed"} | json uri="request.uri", status="status", size="size", ctype="resp_headers[\\"Content-Type\\"][0]" | line_format "{{.uri}}"'}],
 "transformations":[
   {"id":"extractFields","options":{"source":"labels","format":"json","replace":False,"keepTime":False}},
   {"id":"organize","options":{
     "excludeByName":{"Line":True,"id":True,"tsNs":True,"labels":True,"labelTypes":True,"job":True,"filename":True,"__error__":True,
        "service_name":True,"detected_level":True,"route":True,"lat":True,"lon":True,"asn":True,"country_name":True,"category":True},
     "indexByName":{"Time":0,"uri":1,"status":2,"size":3,"ctype":4,"ip":5,"country":6,"city":7,"org":8},
     "renameByName":{"Time":"when","size":"bytes","ctype":"content type","org":"network"}}}],
 "fieldConfig":{"defaults":{"custom":{"filterable":True}},"overrides":[
   {"matcher":{"id":"byName","options":"uri"},"properties":[{"id":"custom.cellOptions","value":{"type":"color-text"}},{"id":"color","value":{"mode":"fixed","fixedColor":"#ff2d2d"}}]}]},
 "options":{"showHeader":True,"cellHeight":"sm","sortBy":[{"displayName":"when","desc":True}]}
})
var=lambda name,label:{"name":name,"label":label,"type":"query","datasource":DS,
  "query":{"label":name,"refId":"LokiVariableQueryEditor-VariableQuery","stream":"","type":1},
  "definition":f"label_values({name})","multi":True,"includeAll":True,"allValue":".*",
  "current":{"selected":True,"text":["All"],"value":["$__all"]},"refresh":2,"sort":1}
order=kpi_panels+[p for p in panels if p["id"] in (1,2)]+perf_panels+[p for p in panels if p["id"] not in (1,2)]
y=0
for p in order:
  p["gridPos"]["y"]=y
  if p["gridPos"]["x"]+p["gridPos"]["w"]>=24: y+=p["gridPos"]["h"]
panels=order
traffic={"uid":"trafficmap-traffic","title":"Traffic","tags":["trafficmap"],"timezone":"browser",
 "editable":False,"refresh":"1m","time":{"from":"now-24h","to":"now"},"schemaVersion":41,"version":1,
 "templating":{"list":[var("category","Category"),var("country","Country")]},"panels":panels}

# ----------------------------------------------------------------- Server --

PDS = {"type": "prometheus", "uid": "prometheus"}
# cAdvisor labels container series with container_id only; the names come
# from up{job="docker_names"} (see config/alloy/metrics.alloy).
NAMES = 'max by (container_id, container_name) (up{job="docker_names"}) * 0 + 1'


def by_name(expr):
    return 'sum by (container_name) (sum by (container_id) (%s) * on (container_id) group_left (container_name) (%s))' % (expr, NAMES)

spanels = []
pid = [0]


def nid():
    pid[0] += 1
    return pid[0]


def row(title):
    spanels.append({"id": nid(), "type": "row", "title": title, "collapsed": False,
                   "gridPos": {"x": 0, "y": 0, "w": 24, "h": 1}, "panels": []})


def t(expr, legend="", ref="A", instant=False):
    d = {"refId": ref, "datasource": PDS, "expr": expr, "legendFormat": legend, "editorMode": "code"}
    if instant:
        d["instant"] = True
        d["range"] = False
    return d


def stat(title, targets, w, unit="short", thresholds=None, decimals=None, h=5):
    fc = {"unit": unit, "color": {"mode": "thresholds"},
          "thresholds": {"mode": "absolute", "steps": thresholds or [{"color": "#4caf50", "value": None}]}}
    if decimals is not None:
        fc["decimals"] = decimals
    spanels.append({"id": nid(), "type": "stat", "title": title, "datasource": PDS,
                   "gridPos": {"x": 0, "y": 0, "w": w, "h": h}, "targets": targets,
                   "fieldConfig": {"defaults": fc, "overrides": []},
                   "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                               "colorMode": "value", "graphMode": "area", "textMode": "auto", "justifyMode": "auto"}})


def ts(title, targets, w, unit="short", stack=False, h=8, minv=None, maxv=None):
    custom = {"drawStyle": "line", "lineWidth": 1, "fillOpacity": 15, "showPoints": "never", "spanNulls": True}
    if stack:
        custom["stacking"] = {"mode": "normal", "group": "A"}
    d = {"unit": unit, "custom": custom, "color": {"mode": "palette-classic"}}
    if minv is not None:
        d["min"] = minv
    if maxv is not None:
        d["max"] = maxv
    spanels.append({"id": nid(), "type": "timeseries", "title": title, "datasource": PDS,
                   "gridPos": {"x": 0, "y": 0, "w": w, "h": h}, "targets": targets,
                   "fieldConfig": {"defaults": d, "overrides": []},
                   "options": {"legend": {"showLegend": True, "displayMode": "list", "placement": "bottom", "calcs": ["mean", "max"]},
                               "tooltip": {"mode": "multi", "sort": "desc"}}})


GOOD, WARN, BAD = "#4caf50", "#f5b400", "#ff2d2d"
pct = [{"color": GOOD, "value": None}, {"color": WARN, "value": 70}, {"color": BAD, "value": 90}]
NET = 'device!~"lo|veth.*|br-.*|docker.*"'
ROOT = 'mountpoint="/"'

row("Server")
stat("CPU", [t('100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[$__rate_interval])))')], 4, unit="percent", decimals=0, thresholds=pct)
stat("Memory", [t('100 * (1 - sum(node_memory_MemAvailable_bytes) / sum(node_memory_MemTotal_bytes))')], 4, unit="percent", decimals=0, thresholds=pct)
stat("Disk /", [t('100 * (1 - max(node_filesystem_avail_bytes{%s}) / max(node_filesystem_size_bytes{%s}))' % (ROOT, ROOT))], 4,
     unit="percent", decimals=0, thresholds=[{"color": GOOD, "value": None}, {"color": WARN, "value": 80}, {"color": BAD, "value": 90}])
stat("Disk free /", [t('max(node_filesystem_avail_bytes{%s})' % ROOT)], 4, unit="bytes", decimals=1)
stat("Load (1 min) per CPU", [t('max(node_load1) / count(count by (cpu) (node_cpu_seconds_total))')], 4, decimals=2,
     thresholds=[{"color": GOOD, "value": None}, {"color": WARN, "value": 0.8}, {"color": BAD, "value": 1.5}])
stat("Uptime", [t('max(time() - node_boot_time_seconds)')], 4, unit="s", decimals=0)
ts("CPU by mode", [t('100 * sum by (mode) (rate(node_cpu_seconds_total{mode!="idle"}[$__rate_interval])) / scalar(count(count by (cpu) (node_cpu_seconds_total)))', "{{mode}}")],
   8, unit="percent", stack=True, minv=0)
ts("Memory", [t('sum(node_memory_MemTotal_bytes) - sum(node_memory_MemAvailable_bytes)', "used", "A"),
              t('sum(node_memory_MemTotal_bytes)', "total", "B")], 8, unit="bytes", minv=0)
ts("Disk and network", [t('sum(rate(node_disk_read_bytes_total[$__rate_interval]))', "disk read", "A"),
                        t('sum(rate(node_disk_written_bytes_total[$__rate_interval]))', "disk write", "B"),
                        t('sum(rate(node_network_receive_bytes_total{%s}[$__rate_interval]))' % NET, "net in", "C"),
                        t('sum(rate(node_network_transmit_bytes_total{%s}[$__rate_interval]))' % NET, "net out", "D")], 8, unit="Bps", minv=0)

row("Containers (Docker)")
ts("CPU by container (cores)", [t(by_name('rate(container_cpu_usage_seconds_total[$__rate_interval])'), "{{container_name}}")], 12, minv=0)
ts("Memory by container", [t(by_name('container_memory_working_set_bytes'), "{{container_name}}")], 12, unit="bytes", minv=0)

# lay out left to right, wrapping at 24 columns
x = y = rowh = 0
for p in spanels:
    g = p["gridPos"]
    if p["type"] == "row" or x + g["w"] > 24:
        y += rowh
        x = rowh = 0
    g["x"], g["y"] = x, y
    if p["type"] == "row":
        y += 1
        continue
    x += g["w"]
    rowh = max(rowh, g["h"])

server = {"uid": "trafficmap-server", "title": "Server", "tags": ["trafficmap"], "timezone": "browser",
        "editable": False, "refresh": "1m", "time": {"from": "now-6h", "to": "now"}, "schemaVersion": 41, "version": 1,
        "panels": spanels}

for name, dash in (("traffic", traffic), ("server", server)):
    (OUT / f"{name}.json").write_text(json.dumps(dash, indent=2, ensure_ascii=False) + "\n")
