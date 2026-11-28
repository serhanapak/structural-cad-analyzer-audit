# Read-only DXF viewer prototype

The Qt UI is an optional desktop dependency and is not imported by the analysis
engine. Install it with `pip install -e '.[gui]'`, then launch with
`pafta-gui path/to/drawing.dxf` or `python -m gui path/to/drawing.dxf`.

The viewer opens DXF files read-only. It shows raw drawing coordinates and the
raw `$INSUNITS` header value as separate information; it does not infer units or
call the structural analysis engine. The mouse wheel zooms toward the pointer;
middle-button drag pans and middle-button double-click fits the drawing. On a
trackpad, two-finger scrolling pans and pinch zooms toward the gesture location.
Press `F` to fit, `Esc` to cancel region selection or clear selection, and use
the Layers dock to toggle displayed layers. Double-click an analysis result to
focus its geometry. Select geometry or text to inspect its source handle and
DXF properties.

The display is a review prototype, not a CAD editor or lossless renderer. Curves
are tessellated for display, font metrics are approximate, and some annotation,
linetype, lineweight, dynamic block, and XCLIP behavior may differ from CAD
software. The Drawing information command reports unrendered entities and the
load-time/memory measurements for the current process.
