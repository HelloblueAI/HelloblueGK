# Scripts Directory

This directory contains utility scripts for the HelloblueGK project, organized by function.

## Directory Structure

### 📁 Visualization/
Scripts for generating visualizations, diagrams, and images.

- `engine_visualization.py` - Core engine visualization utilities
- `generate_engine_image.py` - Automated image generation for engine designs

**Usage:**
```bash
python Scripts/Visualization/engine_visualization.py
python Scripts/Visualization/generate_engine_image.py
```

### 📁 Integration/
Scripts for integrating with external tools and platforms.

- `open_in_plasticity.py` - Opens designs in Plasticity 3D modeling software

**Usage:**
```bash
python Scripts/Integration/open_in_plasticity.py
```

## Optional CAD sidecar

CadQuery tools live in [`Cad/`](../Cad/README.md), not in this scripts directory.
They are optional and currently limited to a 50 mm calibration cube. See
[`Docs/Technical/CAD_INTEGRATION.md`](../Docs/Technical/CAD_INTEGRATION.md).

## Requirements

Most scripts require Python 3.9+ and may have additional dependencies. Check individual script headers for specific requirements.

## Related Directories

- [Documentation](../Docs/) - Project documentation
- [Designs](../Docs/Designs/) - Engine design files
- [Assets](../Assets/) - Project assets and images

## Navigation

Return to [Project Root](../README.md)

