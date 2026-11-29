# QGIS Electrical Project — Usage Guide

This guide covers day-to-day usage: adding features, wiring runs, and filtering to a specific circuit.

## 1) Adding features

See **Layers and adding features** in [README.md](README.md), and always run `python scripts/check_data.py` after changes.

## 2) Per-floor workflow
- Keep **one floorplan group visible at a time** while digitizing.
- Optionally filter each vector layer by `floor`:
  - Right-click layer → **Filter…** → `"floor" = '1'` (values: `basement`, `1`, `2`).

## 3) Filtering to a single circuit (multi-layer)
Two options:

**A) Built-in helper functions**
- Open **Plugins → Python Console**.
- In the console, type:
  ```python
  focus_circuit('14')      # show only breaker 14 (or a lan cable/plate id like 'D1-5')
  # ...when done
  clear_circuit_focus()
  ```
  (These functions are defined when you ran `scripts/apply_static_styles.py`. If you need them again, just re-run that script.)

**B) Layer filter (GUI)**
- Right-click each layer → **Filter…** → `"circuit_id" = '14'`.
- Clear later via the same dialog.

## 4) Tips
- **Snapping:** Project → Snapping Options → enable “Vertex and Segment”, tolerance ~10 px.
- **Tracing runs:** Enable the Trace Digitizing tool for smooth lines along walls.
- **Themes:** Save Map Themes per floor so you can switch views with one click (View → Panels → Map Themes).
- **Backups:** The GeoJSON in `data/` is your source of truth. Consider versioning with git.

## 5) Color Legend (static)
- Outlets/receptacles: **Red**
- Lights: **Yellow**
- LAN (plates, cameras, APs): **Blue**
- Switches: **Pink**
- Panels: **Orange**
- Junction boxes: **Green**
- In-panel equipment: **Gray**
- Furnaces: **Purple**
- Hardwired appliances: **Brown**
- Runs:
  - power: **Red**
  - data: **Blue**
  - security: **Yellow**
  - av: **Light blue**

---
### Troubleshooting
- **Icons appear as circles or ?** Add your icons folder under **Settings → Options → System → SVG Paths** and/or edit `ICON_DIR` inside `scripts/apply_static_styles.py`.
- **Floorplan PNG warnings:** run `scripts/worldify_pngs.sh /path/to/floorplans` and add the PNGs again.
- **Labels too dense:** zoom in or change label rendering in Layer Properties → Labels.