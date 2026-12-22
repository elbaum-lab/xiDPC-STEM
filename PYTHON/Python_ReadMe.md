# xiDPC-STEM in Python

[Back to the main README](../README.md)

`panther_xDPC.py` combines four Panther detector segments per ring and tilt angle into MRC tilt-series stacks. You can pass settings on the command line, in a configuration file, or both. **Command-line options override the corresponding settings in the configuration file** for that run.

## Installation

Install the dependencies in the Python environment you will use for processing, then check the available options.

```bash
python -m pip install numpy "scipy>=1.10" mrcfile
python panther_xDPC.py --help
```

The examples assume the script is named `panther_xDPC.py`. If your copy has a date prefix, use its full filename in each command.

## Quick start

Run both commands from the directory containing [panther_xDPC.py](panther_xDPC.py). Place the segment images in a subfolder named `Segments/` and replace `file_name` with your dataset prefix.

**1. Create a configuration file.** Use a channel 1 image from the inner bright-field ring as the seed. Any available tilt angle works, including a nonzero angle.

```bash
python panther_xDPC.py Segments/file_name_BF-S_Inner1_tilt000.mrc \
    --work-directory . --write-config run.cfg
```

This writes the settings to `run.cfg` and exits before processing. Review the file and edit any settings you want to reuse. Relative paths are resolved from the directory where you run Python.

**2. Process up to four tilts in parallel.**

```bash
python panther_xDPC.py -c run.cfg --jobs 4
```

The script reads the images from `Segments/` and writes the results to the current directory. The input files remain unchanged. The default is one worker. Use `--jobs 0` for all available CPUs, or reduce the worker count if memory is limited.

## Input files and tilt angles

By default, the script expects all three rings, with segments numbered 1 through 4 for each tilt. That amounts to 12 files per tilt.

| Ring used with `--rings` | Example filename for segment 1 at 0° |
| --- | --- |
| `BF_Inner` | `file_name_BF-S_Inner1_tilt000.mrc` |
| `DF_Inner` | `file_name_DF-S_Inner1_tilt000.mrc` |
| `DF_Outer` | `file_name_DF-S_Outer1_tilt000.mrc` |

The script infers the tilt range and step from the filenames. For example, −60°, 0° and +60° use `tilt-60.mrc`, `tilt000.mrc` and `tilt060.mrc`. Every expected angle must have all four segments for each selected ring.

To process only the inner bright-field ring and save three contrasts in a separate directory, run

```bash
python panther_xDPC.py -c run.cfg --jobs 4 \
    --rings BF_Inner --outputs sBF pBF piDPC1 --work-directory results
```

To restrict a series to −30° through +30° in 2° steps, add `--first-tilt -30 --last-tilt 30 --step-tilt 2`. For descending order, swap the endpoints and use `--step-tilt -2`.

## Outputs

The default run writes six MRC stacks per ring, each cropped by 8 pixels on every edge. Filenames follow the pattern `<prefix>_<ring-token>_<contrast>.mrc`, for example `file_name_BF-S_Inner_iDPC1.mrc`.

| Contrast | Description |
| --- | --- |
| `sBF` | Mean of the four original segment images |
| `pBF` | Mean of the four shift-corrected segment images |
| `iDPC` | Integrated DPC before shift correction |
| `iDPC1` | Integrated DPC after shift correction |
| `iDPC2` | Mean-subtracted difference between the integrations before output filtering |
| `piDPC1` | Smoothed difference between `iDPC1` and a reconstruction with additional segment offsets |

Use `--bf-disk` to specify the outermost ring for shift correction and DPC processing. For example, `--bf-disk DF_Inner` limits the outer dark-field ring to `sBF` if requested. Use `--rings` to exclude a ring entirely.

The run log defaults to `YourLogFile.txt`. Each ring processed with shift correction also gets a log such as `BF_Inner_shifts.log`. Use a different `--work-directory` for each run if you want to keep earlier stacks and logs.

## Command-line reference

The tables show built-in defaults. Settings in a configuration file override these defaults, and explicit command-line values take precedence for the current run.

### Files and execution

| Argument | Default | Purpose |
| --- | --- | --- |
| `-h`, `--help` | — | Print usage and exit. |
| `seed` | Required for processing | Positional filename identifying the input directory and dataset prefix. Can also be set in the configuration file. |
| `-c`, `--config FILE` | None | Read settings from the specified file. |
| `--write-config [FILE]` | Off | Save effective settings and exit. Omit the filename to print them. |
| `--work-directory PATH` | Current directory | Create or reuse this output directory. |
| `--log-name FILE` | `YourLogFile.txt` | Set the run log filename. |
| `-j`, `--jobs N` | `1` | Process up to N tilts concurrently. Use 0 for all available CPUs. |
| `--seed-suffix TEXT` | `_BF-S_Inner1_tilt000.mrc` | Remove this suffix to identify the prefix. The angle can vary. |
| `--ring-token LABEL TOKEN` | `BF-S_Inner`, `DF-S_Inner`, `DF-S_Outer` | Change one ring's filename token. Repeat for additional rings. |

### Tilt range and outputs

| Option | Default | Purpose |
| --- | --- | --- |
| `--first-tilt DEG` | Lowest angle found | First angle to process. |
| `--last-tilt DEG` | Highest angle found | Last angle to process, inclusive. |
| `--step-tilt DEG` | Inferred | Angular increment. Use a negative step for descending order. |
| `--rings RING [RING ...]` | `BF_Inner DF_Inner DF_Outer` | Read only the listed rings. |
| `--bf-disk RING` | `DF_Outer` | Last ring eligible for shift correction and DPC. |
| `--outputs NAME [NAME ...]` | `sBF iDPC iDPC1 iDPC2 piDPC1 pBF` | Write only the listed contrasts. |
| `--crop PIXELS [PIXELS ...]` | `8 8 8 8` | Specify one margin or four in top, bottom, left, right order. Use 0 to disable cropping. |

### Registration and contrast generation

Registration filters affect shift estimation only. Gaussian widths and shifts are in pixels.

| Option | Default | Purpose |
| --- | --- | --- |
| `--registration-background-sigma` | `30` | Gaussian background subtraction before registration. Use 0 to disable. |
| `--registration-smooth-sigma` | `3` | Smooth images before registration. Use 0 to disable. |
| `--shift-limit` | `50` | Largest plausible segment shift. |
| `--template-fraction` | `0.3` | Fraction excluded at each edge for cross-correlation. The default retains the central 40% of each dimension. Must be between 0 and 0.5, exclusive. |
| `--coarse-sigma` | `10` | Gaussian width for fallback registration. Must be positive. |
| `--subpixel`, `--no-subpixel` | Enabled | Enable or disable Fourier refinement of correlation peaks. |
| `--rotation DEG` | `0` | Rotate the DPC vector before integration. |
| `--idpc-highpass-sigma` | `50` | Gaussian width for background subtraction from iDPC. Use 0 to disable. |
| `--pidpc-smooth-sigma` | `1` | Final Gaussian smoothing of piDPC1. Use 0 to disable. |
| `--pi-dpc-offset SEGMENT DX DY` | `(1, -1)`, `(1, 1)`, `(-1, 1)`, `(-1, -1)` for segments 1–4 | Override one extra piDPC1 offset. Repeat for additional segments. |

For example, to double the additional offsets for all four segments while preserving the original results, run

```bash
python panther_xDPC.py -c run.cfg --work-directory offsets_2px \
    --pi-dpc-offset 1 2 -2 \
    --pi-dpc-offset 2 2 2 \
    --pi-dpc-offset 3 -2 2 \
    --pi-dpc-offset 4 -2 -2
```
