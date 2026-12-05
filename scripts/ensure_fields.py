# QGIS 4.4 — Ensure required fields exist on layers
# Run in QGIS Python Console (Plugins → Python Console → Show Editor → Run)
from qgis.core import QgsProject, QgsField
from qgis.PyQt.QtCore import QVariant

def L(name):
    items = QgsProject.instance().mapLayersByName(name)
    return items[0] if items else None

def ensure_fields(layer_name, fields):
    v = L(layer_name)
    if not v:
        print(f'{layer_name}: not found'); return
    prov = v.dataProvider()
    existing = {f.name() for f in prov.fields()}
    new_fields = []
    for name, qtype in fields:
        if name not in existing:
            new_fields.append(QgsField(name, qtype))
    if new_fields:
        prov.addAttributes(new_fields)
        v.updateFields()
        print(f'{layer_name}: added {[f.name() for f in new_fields]}')
    else:
        print(f'{layer_name}: all fields present.')

ensure_fields('fixtures', [
    ('id', QVariant.String),
    ('type', QVariant.String),
    ('subtype', QVariant.String),
    ('floor', QVariant.String),
    ('circuit_id', QVariant.String),
    ('panel', QVariant.String),
    ('breaker', QVariant.String),
    ('panel_label', QVariant.String),
    ('notes', QVariant.String),
])

ensure_fields('switches', [
    ('id', QVariant.String),
    ('type', QVariant.String),
    ('subtype', QVariant.String),
    ('floor', QVariant.String),
    ('circuit_id', QVariant.String),
    ('notes', QVariant.String),
])

ensure_fields('panels', [
    ('id', QVariant.String),
    ('location', QVariant.String),
    ('circuit_id', QVariant.String),
    ('notes', QVariant.String),
    ('floor', QVariant.String),
    ('main_breaker_amps', QVariant.Int),
    ('slots', QVariant.Int),
    ('power_sensors', QVariant.String),  # comma-separated HA power entity IDs
])

ensure_fields('runs', [
    ('id', QVariant.String),
    ('run_type', QVariant.String),   # power | data | security | av
    ('floor', QVariant.String),
    ('circuit_id', QVariant.String),
    ('notes', QVariant.String),
])

ensure_fields('lan', [
    ('id', QVariant.String),
    ('kind', QVariant.String),        # jack | camera | ap | other
    ('plate', QVariant.String),
    ('floor', QVariant.String),
    ('from', QVariant.String),
    ('location', QVariant.String),
    ('length_ft', QVariant.Int),
    ('installed', QVariant.Date),
    ('cable_type', QVariant.String),
    ('color', QVariant.String),
    ('route', QVariant.String),
    ('speed_test', QVariant.String),
    ('notes', QVariant.String),
    ('connected_to', QVariant.String),
])

ensure_fields('breakers', [
    ('circuit_id', QVariant.String),
    ('panel', QVariant.String),
    ('amps', QVariant.Int),
    ('protection', QVariant.String),  # standard | AFCI | GFCI | DFCI
    ('audited', QVariant.Date),
    ('notes', QVariant.String),
    ('power_sensors', QVariant.String),  # comma-separated HA power entity IDs
])

print("Done.")