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
    "tilt_step": "auto",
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

def parse_step(value):
    """Normalize the winning CLI/config value after applying precedence."""
    if value.strip().lower() in ("", "auto"):
        return None
    try:
        number = float(value)
    except ValueError:
        number = 0
    if not number.is_integer() or number <= 0:
        raise ValueError("tilt step must be auto or a positive whole number of degrees")
    return int(number)


def extract_tilt_parameters(file_names, override=None):
    """Resolve one series from matching seed files, before launching MATLAB."""
    files = {}
    for name in file_names:
        match = re.search(r"tilt(-?\d+)\.mrc$", name)
        if match:
            angle = int(match.group(1))
            if angle in files:
                raise ValueError(f"multiple files for {angle} degrees; narrow --search-pattern")
            files[angle] = name

    angles = sorted(files)
    if len(angles) < 2:
        raise ValueError("need at least two distinct tilt angles")
    # panther_xDPC.m substitutes this literal suffix for every input and output.
    if 0 not in files or not files[0].endswith("1_tilt000.mrc"):
        raise ValueError("MATLAB requires a segment 1 seed ending in 1_tilt000.mrc")

    first, last = angles[0], angles[-1]
    if override is None:
        gaps = {b - a for a, b in zip(angles, angles[1:])}
        if len(gaps) != 1:
            raise ValueError(f"irregular tilt spacing {sorted(gaps)}; check missing images "
                             "or select a regular subset with --tilt-step")
        step = gaps.pop()
    else:
        step = override
        if (last - first) % step:
            raise ValueError(f"step {step} cannot reach {last} from {first}")
        for angle in range(first, last + 1, step):
            if angle not in files:
                raise ValueError(f"missing tilt {angle} for step {step}")

    return first, last, step, files[0]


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
        metavar="DEG|auto",
        default=argparse.SUPPRESS,
        help="Positive whole-degree step or auto (default: auto per series)",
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
            settings["tilt_step"] = config["tilt_step"]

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
        "tilt_step": getattr(args, "tilt_step", None),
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

    try:
        settings["tilt_step"] = parse_step(settings["tilt_step"])
    except ValueError as exc:
        parser.error(str(exc))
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
    print(f"  Tilt step: {settings['tilt_step'] or 'auto'}")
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
        # Keep the detected value local to this series.
        try:
            neg_tilt, pos_tilt, tilt_step, center_filename = extract_tilt_parameters(
                file_names, settings["tilt_step"]
            )
        except ValueError as exc:
            print(f"Skipping {data_dir}: {exc}")
            continue

        source = "detected" if settings["tilt_step"] is None else "override"
        print(f"Tilt step: {tilt_step} degrees ({source})")
        center_tilt_path = os.path.join(
            data_dir,
            center_filename,
        )

        print(f"Data directory: {data_dir}")
        print(f"Last tilt: {pos_tilt}")
        print(f"First tilt: {neg_tilt}")
        print(f"Zero-tilt seed: {center_filename}")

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
                tilt_step,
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

