import os
import re
import subprocess
import argparse
import configparser


# ============================================================================
# Default settings
# ============================================================================

DEFAULTS = {
    "parent_directory": None,
    "search_pattern": "BF-S_Inner1",
    "tilt_step": 2.0,
    "semi_angle": 1.2,
    "wavelength": 0.0025,
    "bf_disk_location": "DF_Outer",
    "matlab_folder": "/home/labs/elbaum/Collaboration",
    "matlab_function": "panther_iDPC_function_PK4",
    "overwrite": True,
}


# ============================================================================
# Tilt parameter extraction
# ============================================================================

def extract_tilt_parameters(file_names):
    """
    Extract tilt angles from file names and determine the angular range
    and the central tilt image.

    Accepted filename examples:

        tilt000.mrc
        tilt005.mrc
        tilt010.mrc
        tilt20.mrc
        tilt-05.mrc
        tilt-10.mrc
        tilt-20.mrc

    The number of digits is not important.

    The central tilt is defined as the available image closest to the
    midpoint between the minimum and maximum tilt angles.

    For example:

        -10 ... +10  -> midpoint = 0   -> use 0
          0 ... +20  -> midpoint = 10  -> use +10
        -20 ... 0    -> midpoint = -10 -> use -10

    Returns
    -------
    max_pos_tilt : int or None
        Maximum positive tilt angle.

    min_neg_tilt : int or None
        Minimum (most negative) tilt angle.

    center_tilt : int or None
        Tilt angle of the selected central image.

    center_filename : str or None
        Filename of the selected central image.
    """

    tilt_files = []

    for name in file_names:

        # Match "tilt" followed by an optional minus sign and one or more
        # digits, followed by ".mrc".
        match = re.search(r"tilt(-?\d+)\.mrc", name)

        if not match:
            continue

        tilt = int(match.group(1))
        tilt_files.append((tilt, name))

    if not tilt_files:
        return None, None, None, None

    # Sort by tilt angle
    tilt_files.sort(key=lambda x: x[0])

    # Minimum and maximum available tilts
    min_tilt = tilt_files[0][0]
    max_tilt = tilt_files[-1][0]

    # Positive and negative limits
    max_pos_tilt = max_tilt if max_tilt > 0 else None
    min_neg_tilt = min_tilt if min_tilt < 0 else None

    # Midpoint of the available angular range
    center_angle = (min_tilt + max_tilt) / 2

    # Select the available tilt closest to the midpoint.
    #
    # If there is an exact tie, prefer the tilt closer to zero.
    center_tilt, center_filename = min(
        tilt_files,
        key=lambda x: (
            abs(x[0] - center_angle),
            abs(x[0]),
        ),
    )

    return (
        max_pos_tilt,
        min_neg_tilt,
        center_tilt,
        center_filename,
    )


# ============================================================================
# MATLAB execution
# ============================================================================

def execute_matlab_script(
    matlab_folder,
    matlab_function_name,
    file_path,
    neg_tilt,
    pos_tilt,
    tilt_step,
    semi_angle,
    wavelength,
    work_dir,
    disk,
):
    """
    Execute the specified MATLAB function.
    """

    command = [
        "matlab",
        "-nodisplay",
        "-useStartupFolderPref",
        "-batch",
        (
            f"{matlab_function_name.strip()} "
            f"{file_path} "
            f"{work_dir} "
            f"{neg_tilt} "
            f"{pos_tilt} "
            f"{tilt_step} "
            f"{semi_angle} "
            f"{wavelength} "
            f"{disk}"
        ),
    ]

    print("MATLAB command:")
    print(" ".join(command))
    print()

    # Change to MATLAB folder only for this subprocess execution.
    original_dir = os.getcwd()

    try:
        os.chdir(matlab_folder)

        subprocess.run(
            command,
            check=True,
        )

    finally:
        os.chdir(original_dir)


# ============================================================================
# Configuration file
# ============================================================================

def load_config(config_file):
    """
    Load the [xiDPC] section from a configuration file.
    """

    config = configparser.ConfigParser(
        comment_prefixes=("#", ";")
    )

    read_files = config.read(config_file)

    if not read_files:
        raise FileNotFoundError(
            f"Could not read configuration file: {config_file}"
        )

    if "xiDPC" not in config:
        raise ValueError(
            f"Config file {config_file} must contain a [xiDPC] section"
        )

    return config["xiDPC"]


# ============================================================================
# Command-line parsing
# ============================================================================

def parse_arguments():
    """
    Parse command-line arguments and combine them with the configuration.

    Precedence:

        1. Hard-coded defaults
        2. Configuration file
        3. Command-line arguments

    Therefore, command-line arguments always have the highest priority.
    """

    parser = argparse.ArgumentParser(
        description="Process Panther data for xiDPC analysis",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    # ------------------------------------------------------------------------
    # Configuration file
    # ------------------------------------------------------------------------

    parser.add_argument(
        "--config",
        "-c",
        type=str,
        default=None,
        help="Path to xiDPC.conf configuration file",
    )

    # ------------------------------------------------------------------------
    # Configuration parameters
    #
    # All values default to None here deliberately. This allows us to tell
    # whether a value was actually supplied on the command line.
    # ------------------------------------------------------------------------

    parser.add_argument(
        "--parent-directory",
        "-d",
        type=str,
        default=None,
        help="Directory containing the directories of the individual files",
    )

    parser.add_argument(
        "--search-pattern",
        "-p",
        type=str,
        default=None,
        help="Search pattern for files",
    )

    parser.add_argument(
        "--tilt-step",
        "-t",
        type=float,
        default=None,
        help="Tilt step in degrees",
    )

    parser.add_argument(
        "--semi-angle",
        "-s",
        type=float,
        default=None,
        help="Semiconvergence angle in mrad",
    )

    parser.add_argument(
        "--wavelength",
        "-w",
        type=float,
        default=None,
        help="Wavelength in nm",
    )

    parser.add_argument(
        "--bf-disk-location",
        "-b",
        type=str,
        default=None,
        choices=["BF_Inner", "DF_Inner", "DF_Outer"],
        help="Location of the BF disk",
    )

    parser.add_argument(
        "--matlab-folder",
        "-m",
        type=str,
        default=None,
        help="Path to the MATLAB folder",
    )

    parser.add_argument(
        "--matlab-function",
        "-f",
        type=str,
        default=None,
        help="Name of the MATLAB function to execute",
    )

    parser.add_argument(
        "--overwrite",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Overwrite existing results",
    )

    # ------------------------------------------------------------------------
    # Parse CLI arguments
    # ------------------------------------------------------------------------

    args = parser.parse_args()

    # ------------------------------------------------------------------------
    # Start with hard-coded defaults
    # ------------------------------------------------------------------------

    settings = DEFAULTS.copy()

    # ------------------------------------------------------------------------
    # Read configuration file
    #
    # Config values overwrite hard-coded defaults.
    # ------------------------------------------------------------------------

    if args.config:

        config = load_config(args.config)

        if "parent_directory" in config:
            settings["parent_directory"] = config["parent_directory"]

        if "search_pattern" in config:
            settings["search_pattern"] = config["search_pattern"]

        if "tilt_step" in config:
            settings["tilt_step"] = config.getfloat("tilt_step")

        if "semi_angle" in config:
            settings["semi_angle"] = config.getfloat("semi_angle")

        if "wavelength" in config:
            settings["wavelength"] = config.getfloat("wavelength")

        if "bf_disk_location" in config:
            settings["bf_disk_location"] = config["bf_disk_location"]

        if "matlab_folder" in config:
            settings["matlab_folder"] = config["matlab_folder"]

        if "matlab_function" in config:
            settings["matlab_function"] = config["matlab_function"]

        if "overwrite" in config:
            settings["overwrite"] = config.getboolean("overwrite")

    # ------------------------------------------------------------------------
    # Finally, apply command-line arguments
    #
    # Explicit CLI values overwrite both config-file and default values.
    # ------------------------------------------------------------------------

    cli_values = {
        "parent_directory": args.parent_directory,
        "search_pattern": args.search_pattern,
        "tilt_step": args.tilt_step,
        "semi_angle": args.semi_angle,
        "wavelength": args.wavelength,
        "bf_disk_location": args.bf_disk_location,
        "matlab_folder": args.matlab_folder,
        "matlab_function": args.matlab_function,
        "overwrite": args.overwrite,
    }

    for key, value in cli_values.items():

        if value is not None:
            settings[key] = value

    # ------------------------------------------------------------------------
    # Validate required parameters
    # ------------------------------------------------------------------------

    if settings["parent_directory"] is None:
        parser.error(
            "--parent-directory is required "
            "(or must be set in the config file)"
        )

    if settings["matlab_folder"] is None:
        parser.error(
            "--matlab-folder is required "
            "(or must be set in the config file)"
        )

    return settings


# ============================================================================
# Main
# ============================================================================

if __name__ == "__main__":

    settings = parse_arguments()

    print("Off I go")
    print()
    print("Configuration:")
    print(f"  Parent directory: {settings['parent_directory']}")
    print(f"  Search pattern: {settings['search_pattern']}")
    print(f"  Tilt step: {settings['tilt_step']}")
    print(f"  Semi angle: {settings['semi_angle']}")
    print(f"  Wavelength: {settings['wavelength']}")
    print(f"  BF disk location: {settings['bf_disk_location']}")
    print(f"  MATLAB folder: {settings['matlab_folder']}")
    print(f"  MATLAB function: {settings['matlab_function']}")
    print(f"  Overwrite: {settings['overwrite']}")
    print()

    # ------------------------------------------------------------------------
    # Check parent directory
    # ------------------------------------------------------------------------

    if not os.path.isdir(settings["parent_directory"]):
        raise FileNotFoundError(
            f"Parent directory does not exist: "
            f"{settings['parent_directory']}"
        )

    # ------------------------------------------------------------------------
    # Iterate over directories in the parent directory
    # ------------------------------------------------------------------------

    for folder in sorted(os.listdir(settings["parent_directory"])):

        work_dir = os.path.join(
            settings["parent_directory"],
            folder,
        )

        if not os.path.isdir(work_dir):
            continue

        print("=" * 80)
        print(f"Processing folder: {work_dir}")

        # --------------------------------------------------------------------
        # Find tilt files in the working directory
        # --------------------------------------------------------------------

        file_names = [
            f
            for f in os.listdir(work_dir)
            if (
                settings["search_pattern"] in f
                and os.path.isfile(os.path.join(work_dir, f))
                and re.search(r"tilt-?\d+\.mrc$", f)
            )
        ]

        data_dir = work_dir

        # --------------------------------------------------------------------
        # If no tilt images were found and overwrite is enabled,
        # check the Segments subfolder.
        # --------------------------------------------------------------------

        if not file_names and settings["overwrite"]:

            segments_work_dir = os.path.join(
                work_dir,
                "Segments",
            )

            if os.path.isdir(segments_work_dir):

                file_names = [
                    f
                    for f in os.listdir(segments_work_dir)
                    if (
                        settings["search_pattern"] in f
                        and os.path.isfile(
                            os.path.join(segments_work_dir, f)
                        )
                        and re.search(r"tilt-?\d+\.mrc$", f)
                    )
                ]

                if file_names:
                    data_dir = segments_work_dir

        # --------------------------------------------------------------------
        # Skip folder if no tilt files were found
        # --------------------------------------------------------------------

        if not file_names:

            print(
                f"No tilt images found in {work_dir}"
                f" or its 'Segments' subfolder. "
                f"Skipping."
            )
            continue

        # --------------------------------------------------------------------
        # Determine tilt range and central tilt
        # --------------------------------------------------------------------

        (
            pos_tilt,
            neg_tilt,
            center_tilt,
            center_filename,
        ) = extract_tilt_parameters(file_names)

        if center_filename is None:

            print(
                f"Could not determine central tilt in {data_dir}. "
                f"Skipping."
            )
            continue

        center_tilt_path = os.path.join(
            data_dir,
            center_filename,
        )

        print(f"Data directory: {data_dir}")
        print(f"Positive tilt: {pos_tilt}")
        print(f"Negative tilt: {neg_tilt}")
        print(f"Central tilt: {center_tilt}")
        print(f"Central tilt file: {center_filename}")

        # --------------------------------------------------------------------
        # Run MATLAB
        # --------------------------------------------------------------------

        try:

            execute_matlab_script(
                settings["matlab_folder"],
                settings["matlab_function"],
                center_tilt_path,
                neg_tilt,
                pos_tilt,
                settings["tilt_step"],
                settings["semi_angle"],
                settings["wavelength"],
                work_dir,
                settings["bf_disk_location"],
            )

        except subprocess.CalledProcessError as exc:

            print(
                f"MATLAB failed for {work_dir} "
                f"with exit code {exc.returncode}."
            )

