# piDPC and pBF data collection and processing
This workflow has been published in [PNASNexus](http://dx.doi.org/10.1093/pnasnexus/pgag390)
## Setup
1. Install AutoScript TEM on the microscope computer and on the SerialEM computer
2. Make sure that AutoScript TEM on the microscope computer is reachable from SerialEM:
   - 2.1 Set the correct IP adress or computername
   - 2.2 Test by e.g. running the '20250609\_PreAquAtItems.txt' script
3. Beam Centering: 
    - 3.1 Center the beam roughly to the center on the detector 
    - 3.2 Fine: 
        - 3.2.1 refine manually by running the '12segments.py' on the microscope computer, or 
        - 3.2.2 automatically by running the '20251202\_CenterBeam.txt' from SerialEM (watch the log carefully). If it doesn't converge properly, center manually (3.2.1) and then again (3.2.2) 



## Collection of the individual segments of the panther detector using SerialEM
1. Depending on your microscope setting, chose different SerialEM scripts: 
   - 1.1 Microscope equipped with a HAADF: 
      - Copy the text of the '20251202\_PreAquAtItems_Krios.txt', '20251202\_CenterBeam_Krios.txt' and '20250609\_Collect_STEM_Segments_Krios.txt' to your SerialEM scripts
      - (These scripts assume, that the HAADF shadows much of the DF-Outer, and renders it practibly unusable for bright field signal detection. Therefore, they center the beam on the DF-Inner) 
   - 1.2 Microscope without a HAADF: 
      - Copy the text of the '20251202\_PreAquAtItems.txt', '20251202\_CenterBeam.txt' and '20250609\_Collect_STEM_Segments.txt' to your SerialEM scripts
      - (These scripts assume the DF-Outer is fully accesible. Therefore, they center the beam on the DF-Outer)
2. The 'PreAquAtItems' script sets the defocus (usually around -0.5 µm), and executes the CenterBeam script to automatically center the diffraction disk on the four segments
3. In the 'Collect_STEM_Segments' set the number of pixels and the dwell time (µs)
4. In the 'AquireAtItems' setup, specify the 'PreAquAtItems' script to run before each item
5. In the Tilt menu, go to 'Run Script in TS', choose the correct script and then '4', to run it before each Record step
6. Specify a 'Dummy Record': in the camera properties set the 'Record mode' to 512 pixels and 0.1 µs dwell time (the lowest possible for each)
7. Set up positions to record tilt series and make sure to save the tilt series into a separate data folder. The 'Collect_STEM_Segments' script will save the data into a subfolder for each item recorded.



## Data processing

xiDPC-STEM combines the four segments of each Panther detector ring at each tilt angle to generate MRC tilt-series stacks. Both implementations estimate relative shifts between segments to correct for parallax.

### Choose a workflow

| Implementation | Processing workflow |
| --- | --- |
| [Python](PYTHON/Python_ReadMe.md) | Process a tilt series without MATLAB. Select detector rings and output contrasts, adjust processing parameters and process multiple tilts in parallel. |
| [MATLAB](MATLAB/MATLAB_ReadMe.md) | Use the original MATLAB implementation for a single tilt series or process multiple series with the Python launcher or MATLAB batch script. |

Each guide includes installation instructions, examples and a full list of options.

### Input data

By default, both implementations expect four segment images per ring, numbered 1–4. A complete acquisition with all three rings contains **12 MRC files per tilt angle**.

| Detector ring | Example filename for segment 1 at 0° |
| --- | --- |
| `BF_Inner` | `file_name_BF-S_Inner1_tilt000.mrc` |
| `DF_Inner` | `file_name_DF-S_Inner1_tilt000.mrc` |
| `DF_Outer` | `file_name_DF-S_Outer1_tilt000.mrc` |

### Output contrasts

Each implementation can generate up to six MRC stacks per ring. The bright-field disk setting determines which rings undergo parallax correction and DPC processing.

| Contrast | Description |
| --- | --- |
| `sBF` | Simple Bright-field: Mean of the four original segment images |
| `pBF` | Parallax corrected Bright-field: Mean of the four parallax-corrected segment images |
| `iDPC` | Integrated differential phase (iDPC) contrast before parallax correction |
| `iDPC1` | Parallax corrected iDPC: Integrated differential phase contrast after parallax correction |
| `iDPC2` | Difference between the uncorrected and corrected integrations before output filtering |
| `piDPC1` | Parallax-filtered iDPC (πDPC): derived by applying additional segment shifts |




## Align the resulting tilt series of a contrast mode (either pBF or piDPC) using IMOD or AreTomo
(Please note, the 'Dummy Record Tilt series' can be used to extract the .rawtlt)
Make sure that AreTomo exports the IMOD files


### Apply the alignment to other contrast modes
1. Create a new folder 
2. Link the relevant tilt series into the new folder
   - 2.1 Merge the tilt series of a contrast mode using the IMOD program 'clip add' if they contain useful signal, e.g. inner + middle + outer ring
3. Copy/link the .xf, .tlt, tilt.com and newst.com (and the other files specified in the two .com files)
4. Execute the 'recon.sh': 
    - 4.1 from the commandline: 
        - 4.1.1 Specify the tilt series and the z-slices to which the tomogram should be trimmed to
        recon.sh 'tomo*.mrc' 117-290
        This will perform rotation around the x-axis (clip rotx) and trimming to the specified slices
        - 4.1.2 Specify the tilt series
        recon.sh 'tomo*.mrc'
        This will perform rotation around the x-axis (clip rotx)
    - 4.2. just execute 'recon.sh'
    This is choose the default settings in the script 
        - 4.2.1 Set trimming to yes or no (line 28, default is no) and specify the z-slices for the final rotated reconstruction (line 29)
        - 4.2.2 If needed, change the filename flag (line 25)

### Postprocessing by 3dcon
as described in [JSB](https://doi.org/10.1016/j.jsb.2023.107982) or [ActaCrystD](https://journals.iucr.org/paper?S205979832600999X)

