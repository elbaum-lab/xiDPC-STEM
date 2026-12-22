# xiDPC-STEM in MATLAB

[Back to the main README](../README.md)

[panther_xDPC.m](panther_xDPC.m) registers the four Panther detector segments at each tilt and generates MRC stacks for each detector ring. Use [Process_Pantherdata.py](Process_Pantherdata.py) to process a directory of tilt series in sequence, use the [MATLAB batch script](#matlab-only-batch-processing), or [call MATLAB directly](#direct-matlab-call) for a single series.

> [!IMPORTANT]
> Start with a copy of one tilt series. At the end of processing, MATLAB moves **every file matching `*tilt*.mrc`** from the series directory into `Segments/`, including unrelated matches. Existing logs and stacks can be replaced. Keep unrelated files and previous results outside the working directory.

## Setup

- Install MATLAB with the Image Processing Toolbox. Make sure the shell can find the `matlab` executable.
- Add [MatTomo](https://bio3d.colorado.edu/imod/matlab.html) and the directory containing `panther_xDPC.m` to the MATLAB search path. Save the path or configure it in `startup.m` so batch sessions inherit it.
- For batch processing, use Python 3.9 or later. The launcher uses only the standard library.

Run the following commands from the repository's `MATLAB/` directory. Check that MATLAB reports a path for each function.

```bash
matlab -batch "which panther_xDPC; which MRCImage; which imgaussfilt; which imtranslate; which normxcorr2"
python Process_Pantherdata.py --help
```

## Prepare the input

Set `parent_directory` to the folder **above** the individual tilt-series folders. The launcher checks each immediate subdirectory in alphabetical order. Put one series in each directory, with the original segment files directly inside it.

For example, if the parent is `/data/Panther`, the first two series could be `/data/Panther/TS01/` and `/data/Panther/TS02/`. Each tilt requires 12 MRC images, four per ring.

| Ring | Example at 0° in TS01 | Segment numbers |
| --- | --- | --- |
| `BF_Inner` | `TS01_BF-S_Inner1_tilt000.mrc` | 1–4 |
| `DF_Inner` | `TS01_DF-S_Inner1_tilt000.mrc` | 1–4 |
| `DF_Outer` | `TS01_DF-S_Outer1_tilt000.mrc` | 1–4 |

Use integer angles formatted as `tilt-60.mrc`, `tilt000.mrc` and `tilt060.mrc` for −60°, 0° and +60°. Keep the prefix consistent. MATLAB reads all three rings regardless of the bright-field disk setting.

### Automatic tilt-step detection

The Python launcher reads the integer angles from filenames matching `search_pattern` in each series directory. It sorts them, uses the minimum and maximum as endpoints and checks that consecutive angles are evenly spaced. For example, one folder can use 2° increments and the next 3° in the same batch. The terminal reports the step used for each folder.

MATLAB builds filenames from the literal `1_tilt000.mrc` suffix. The launcher therefore uses the 0° segment 1 image as its seed, even for an asymmetric range. Each folder needs at least two distinct angles and a 0° seed.

| Desired behaviour | Configuration | Command-line override |
| --- | --- | --- |
| Detect independently for each series | Omit `tilt_step`, leave it blank or use `tilt_step = auto` | `--tilt-step auto` |
| Use a fixed increment | `tilt_step = 3.0` | `-t 3` |

- Automatic mode skips irregular spacing. Both modes skip duplicate angles, insufficient data and missing 0° seeds. The launcher prints the reason and continues with the next folder.
- A positive whole-degree override must reach the last angle exactly from the first. All requested angles must exist. Extra angles are ignored during reconstruction, so a 4° override can select every other image in a complete −60° to +60° series acquired at 2°. The final file move still includes all matching files.
- Detection checks the matching seed files only. It cannot detect missing segments on other channels or distinguish a uniformly subsampled series from a larger acquisition step. Use an explicit step to check an expected increment.

## Python and MATLAB batch processing

Edit [xiDPC.conf](xiDPC.conf). Replace both paths with absolute paths and check the acquisition parameters. Avoid spaces in paths because the launcher inserts them into a MATLAB command without quoting them.

```ini
[xiDPC]
parent_directory = /data/Panther
matlab_folder = /path/to/xiDPC-STEM/MATLAB
search_pattern = BF-S_Inner1
tilt_step = auto
semi_angle = 1.2
wavelength = 0.0025
bf_disk_location = DF_Outer
matlab_function = panther_xDPC
overwrite = True
```

For a first pass, search only the top level of each series directory.

```bash
python Process_Pantherdata.py -c xiDPC.conf --no-overwrite
```

To process images already stored in `Segments/`, enable the fallback search.

```bash
python Process_Pantherdata.py -c xiDPC.conf --overwrite
```

If all inputs are already in `Segments/`, the final MATLAB `movefile` command may report that no files match in the series directory. Check the saved stacks and logs before rerunning.

To override individual settings from the configuration file for one run, use

```bash
python Process_Pantherdata.py --config xiDPC.conf --tilt-step 3.0 --semi-angle 1.5
```

## Command-line options

Command-line values override the corresponding settings in `[xiDPC]`. The launcher uses its built-in defaults for any remaining settings. It reads a configuration file only when you supply `-c` or `--config`.

| Option | Configuration key | Built-in default | Purpose |
| --- | --- | --- | --- |
| `-h`, `--help` | — | — | Print usage and exit. |
| `-c`, `--config FILE` | — | None | Read an INI file containing an `[xiDPC]` section. |
| `-d`, `--parent-directory PATH` | `parent_directory` | Required | Folder containing one subdirectory per tilt series. |
| `-p`, `--search-pattern TEXT` | `search_pattern` | `BF-S_Inner1` | Case-sensitive substring used to find seed candidates. Changing it does not change MATLAB's filename substitutions. |
| `-t`, `--tilt-step DEG` | `tilt_step` | `auto` | Detect the step per series or specify a positive whole-degree increment. Use `-t auto` to override a fixed configuration. |
| `-s`, `--semi-angle MRAD` | `semi_angle` | `1.2` | Probe convergence semi-angle in mrad. See the scaling note below. |
| `-w`, `--wavelength NM` | `wavelength` | `0.0025` | Electron wavelength in nm. See the scaling note below. |
| `-b`, `--bf-disk-location RING` | `bf_disk_location` | `DF_Outer` | Outermost ring for shift correction and DPC processing. |
| `-m`, `--matlab-folder PATH` | `matlab_folder` | `/home/labs/elbaum/Collaboration` | Directory the launcher enters before starting MATLAB. MATLAB uses its startup folder preference. |
| `-f`, `--matlab-function NAME` | `matlab_function` | `panther_iDPC_function_PK4` | MATLAB function name without the extension. The supplied configuration sets this to `panther_xDPC`. |
| `--overwrite`, `--no-overwrite` | `overwrite` | `True` | Enable or disable searching `Segments/` when no matching inputs are found in the series directory. Neither option checks for existing outputs. |

**Scaling.** MATLAB computes a factor from the semi-angle and wavelength, but the active Fourier integration does not apply that factor. Changing these two settings does not rescale the saved contrasts.

To run without a configuration file, explicitly supply the local MATLAB directory and the function name.

```bash
python Process_Pantherdata.py -d /data/Panther -m "$PWD" \
    -f panther_xDPC -t 2 -b DF_Inner --no-overwrite
```

### Bright-field disk settings

| `--bf-disk-location` | Rings producing all six contrasts | Rings producing only `sBF` |
| --- | --- | --- |
| `BF_Inner` | `BF_Inner` | `DF_Inner`, `DF_Outer` |
| `DF_Inner` | `BF_Inner`, `DF_Inner` | `DF_Outer` |
| `DF_Outer` | All three | None |

## MATLAB-only batch processing

Automatic step detection applies to the Python launcher only. Supply the step manually when using MATLAB alone.

Place `run_xDPC_batchscript.m` in the MATLAB startup folder. Check the two variables in the script before starting.

| Variable | Suggested value | Purpose |
| --- | --- | --- |
| `matlab_function` | `panther_xDPC` | Function to call for each series. |
| `search_pattern` | `BF-S_Inner1` | Identifies inner bright-field segment 1 files. |

Run the script in the MATLAB Command Window.

```matlab
run_xDPC_batchscript
```

Supply the following values when prompted. The examples describe a series acquired in 2° increments. Use the values for your acquisition.

| Input | Example | Meaning |
| --- | --- | --- |
| Parent directory | `/data/Panther` | Contains the individual tilt-series directories. |
| Tilt step | `2` | Angular increment in degrees. |
| Semi-angle | `1.2` | Probe convergence semi-angle in mrad. |
| Wavelength | `0.0025` | Electron wavelength in nm. |
| BF disk location | `DF_Outer` | Outermost ring covered by the bright-field disk. |

## Direct MATLAB call

Pass all eight arguments in order as character vectors, including the numeric values. The working directory must already exist. This example assumes a complete series from −60° to +60°.

```matlab
workDir = '/data/Panther/TS01';
seed = fullfile(workDir, 'TS01_BF-S_Inner1_tilt000.mrc');
panther_xDPC(seed, workDir, '-60', '60', '2', '1.2', '0.0025', 'DF_Outer');
```

| Position | MATLAB argument | Parser default | Meaning |
| --- | --- | --- | --- |
| 1 | `Chosen_Filename_first` | `''` | Full path to the 0° inner BF segment 1 image. |
| 2 | `work_directory` | `''` | Existing directory for outputs, logs and the final file move. |
| 3 | `first_tiltangle_str` | `'0'` | First angle in degrees. |
| 4 | `last_tiltangle_str` | `'0'` | Last angle in degrees. |
| 5 | `step_tiltangle_str` | `'0'` | Tilt increment in degrees. Supply a nonzero value. |
| 6 | `thetaBF_str` | `'0'` | Convergence semi-angle passed by the launcher in mrad. |
| 7 | `lambda_str` | `'0'` | Wavelength passed by the launcher in nm. |
| 8 | `bf_disk_str` | `''` | Outermost DPC ring. An empty or unrecognized value enables all three rings. |

## Outputs

MATLAB writes stacks in tilt order to the series directory, for example `TS01_BF-S_Inner_iDPC1.mrc`. It crops 8 pixels from each edge, reducing each image dimension by 16 pixels.

| Suffix | Saved contrast |
| --- | --- |
| `sBF` | Mean of the four original segment images. |
| `pBF` | Mean of the four registered segment images. |
| `iDPC` | Integrated DPC before registration, with a Gaussian background removed (σ = 50 pixels). |
| `iDPC1` | Integrated DPC after registration, with the image mean removed. |
| `iDPC2` | Difference between the uncorrected and corrected integrations before output filtering, with the mean removed. Subtracting the saved stacks gives a different result. |
| `piDPC1` | Difference between the corrected integration and a second integration with additional segment offsets, followed by mean subtraction and Gaussian smoothing (σ = 1 pixel). |

Check `YourLogFile.txt` for input and output paths and the ring-specific logs (for example, `BF_Inner_shifts.log`) for measured segment shifts. With `DF_Outer`, expect 18 stacks per series. Verify the number of projections in each stack against the requested tilt range.

Cropping, registration filters, segment offsets and contrast selection are fixed in the MATLAB source. The launcher processes series sequentially and has no worker-count option.
