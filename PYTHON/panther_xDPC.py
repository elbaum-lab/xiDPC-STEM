#!/usr/bin/env python3
"""Generate Panther iDPC, piDPC, pBF, and sBF MRC tilt-series stacks.

Python port of panther_xDPC.m by Shahar Seifer and Peter Kirchweger,
Elbaum Lab, Weizmann Institute of Science.
The subpixel peak refinement follows the Fourier interpolation in the
MATLAB script, credited there to Matthias Christian Schabel.

Install: python -m pip install numpy "scipy>=1.10" mrcfile

Example (first tilt, last tilt and step are read from the file names; give
--first-tilt/--last-tilt/--step-tilt only to restrict or override them):
    python panther_xDPC.py data/sample_BF-S_Inner1_tilt000.mrc \
        --work-directory results

The seed filename defines the naming pattern. Only files for requested
tilts are read. Input files are left in place.

ANNOTATED, CONFIGURABLE COPY with config-file support.

Config file:
  python panther_xDPC.py --write-config run.cfg      # save all defaults (edit afterwards)
  python panther_xDPC.py -c run.cfg [--jobs 4 ...]   # read it; command-line options win
 Every number that was hard-coded in the original is now a
command-line option whose default equals the original value, so a run without extra
options gives the same result as before. Use --help for the list.

Typical choices:
  --rings BF_Inner               only reconstruct the BF ring
  --outputs sBF pBF iDPC1        only write these contrasts

How the pipeline works, per ring (BF_Inner, DF_Inner, DF_Outer):
  1. Read the 4 detector-segment images of each tilt.
  2. sBF   = plain mean of the 4 segments.
  3. Register the 4 segments to each other (parallax / misalignment):
     6 pairwise normalized cross-correlations -> 4 zero-mean (col, row) shifts.
  4. iDPC  = Fourier integration of the raw DPC gradients (high-passed, sigma 50).
     iDPC1 = same integration after undoing the measured shifts.
     iDPC2 = iDPC - iDPC1 (what the shift correction removed).
     piDPC1 = iDPC1 minus an integration with every segment pushed a further
              +-1 px (parallax-sensitive difference), smoothed with sigma 1.
     pBF  = mean of the shift-corrected segments.
  5. Crop 8 px on each side and write one MRC tilt stack per contrast.

Axis convention (important when comparing with the MATLAB script):
  * MATLAB/MatTomo arrays are (x, y) = (nX, nY), first index = MRC x.
  * mrcfile gives (y, x), so read_projection() transposes. All internal
    arrays here are therefore (x, y) like MATLAB; outputs are transposed back.
  * MATLAB's shift log columns "x" and "y" are the offsets along array
    dimension 2 and 1 respectively, i.e. [col, row] of the internal array
    (image y and image x). This script reproduces that order and labelling.
"""

import argparse
import configparser
import os
import re
import shlex
import textwrap

# One thread per worker: with --jobs N the parallelism is across tilts. Must be set before numpy loads.
for _variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_variable, "1")

from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack
from functools import partial
from itertools import combinations
from math import ceil, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

import mrcfile
import numpy as np
from scipy import ndimage, signal


# Seed = channel 1, tilt 0 of the BF ring; this suffix is stripped to get the prefix.
SEED_SUFFIX = "_BF-S_Inner1_tilt000.mrc"
# Ring label -> filename token. Channel number (1-4) and "_tiltNNN" are appended.
RINGS = {"BF_Inner": "BF-S_Inner", "DF_Inner": "DF-S_Inner", "DF_Outer": "DF-S_Outer"}
# Contrasts written for every ring up to --bf-disk (sBF is always written).
DPC_OUTPUTS = ("iDPC", "iDPC1", "iDPC2", "piDPC1", "pBF")
ALL_OUTPUTS = ("sBF", *DPC_OUTPUTS)  # sBF needs no registration; the others do
CROP = (8, 8, 8, 8)  # top, bottom, left, right in the output image
# MATLAB: img(9:end-8, 9:end-8). Hides the black strips created by shifting.
# Extra (col, row) shift per segment for piDPC1. MATLAB: imtranslate(img_k, -corr_offset(k,:)-[1 -1]),
# -[1 1], -[-1 1], -[-1 -1] for segments 1..4.
PI_DPC_EXTRA_OFFSETS = np.array([[1, -1], [1, 1], [-1, 1], [-1, -1]])
# Pre-filter used only for shift estimation (MATLAB r_mn: imgaussfilt(I - imgaussfilt(I,30), 3)).
REGISTRATION_BACKGROUND_SIGMA = 30
REGISTRATION_SMOOTH_SIGMA = 3
SHIFT_LIMIT = 50           # px; larger measured shifts are treated as implausible (MATLAB shift_limit)
TEMPLATE_FRACTION = 0.3    # template = central part of the image, margin 0.3*size per side
COARSE_SIGMA = 10          # blur (px) of the fallback coarse registration
IDPC_HIGHPASS_SIGMA = 50   # iDPC: raw - gaussian(raw, sigma)
PIDPC_SMOOTH_SIGMA = 1     # piDPC1: final gaussian smoothing
ROTATION = 0.0             # MATLAB angle_ind: rotation of the DPC vector, degrees


def gaussian(image, sigma):
    """Match imgaussfilt's replicate padding and default kernel size."""
    # imgaussfilt: filter size 2*ceil(2*sigma)+1 -> radius ceil(2*sigma); mode="nearest" = replicate.
    # radius= needs scipy >= 1.10.
    return ndimage.gaussian_filter(image, sigma, mode="nearest", radius=ceil(2 * sigma))


def local_sums(image, shape):
    """Sum each template-sized window, including zero-padded edge windows."""
    rows, cols = shape
    # Summed-area table on a zero-padded image, so every full-correlation output
    # position (including partial-overlap edges) gets a window sum, as in normxcorr2.
    integral = np.pad(image, ((rows, rows - 1), (cols, cols - 1)))
    integral = integral.cumsum(axis=0).cumsum(axis=1)
    return (
        integral[rows:, cols:] - integral[:-rows, cols:]
        - integral[rows:, :-cols] + integral[:-rows, :-cols]
    )


def normalized_correlation(template, image):
    """Full normalized cross-correlation with the template mean removed."""
    if np.ptp(template) == 0 or np.ptp(image) == 0:
        return None  # constant input: correlation undefined (MATLAB would warn / give zeros)

    # Same maths as MATLAB normxcorr2: correlate with the mean-removed template and
    # divide by sqrt(template energy * local image energy of each template-sized window).
    centered = template - template.mean()
    template_energy = np.sum(centered**2)

    numerator = signal.correlate(image, centered, mode="full", method="fft")
    image_sum = local_sums(image, template.shape)
    image_energy = local_sums(image**2, template.shape) - image_sum**2 / template.size
    denominator = np.sqrt(template_energy * np.maximum(image_energy, 0))
    # Zero out near-zero denominators. NOTE: this tolerance is Python-specific;
    # MATLAB uses its own internal threshold. Only affects degenerate edge windows.
    tolerance = np.spacing(denominator.max()) * 1000
    return np.divide(
        numerator, denominator, out=np.zeros_like(numerator), where=denominator > tolerance
    )


def absolute_peak(image):
    """Match MATLAB's first maximum in column-major order."""
    # max(abs(C(:))) on a column-major array = argmax on the transpose, first hit wins.
    index = np.abs(image.T).argmax()
    col, row = np.unravel_index(index, image.T.shape)
    return np.array([row, col])  # 0-based (row, col) = MATLAB ind2sub minus 1


def pair_offset(
    moving, reference,
    shift_limit=SHIFT_LIMIT, template_fraction=TEMPLATE_FRACTION,
    coarse_sigma=COARSE_SIGMA, subpixel=True,
):
    """Estimate a pairwise offset in the MATLAB array's (row, column) axes."""
    # = MATLAB r_mn(Imagem=moving, Imagen=reference). Returns [row, col] offset such that
    # moving ~ reference displaced by -offset (this sign is what the 4x4 solve below expects).
    nx, ny = moving.shape
    border_x, border_y = max(1, int(template_fraction * nx)), max(1, int(template_fraction * ny))
    end = np.array([nx - border_x, ny - border_y])  # MATLAB tempux/tempuy
    # MATLAB uses a one-based start and an inclusive endpoint.
    template = moving[border_x - 1 : end[0], border_y - 1 : end[1]]
    correlation = normalized_correlation(template, reference)
    if correlation is None or not np.any(correlation):
        return np.zeros(2)  # nothing to correlate -> no shift

    peak = absolute_peak(correlation)
    offset = peak + 1 - end  # MATLAB: xpeak - tempux, ypeak - tempuy
    # Offset above shift_limit: implausible, so redo on heavily blurred (coarse_sigma) data.
    if np.any(np.abs(offset) > shift_limit):
        coarse = normalized_correlation(
            gaussian(template, coarse_sigma), gaussian(reference, coarse_sigma)
        )
        if coarse is None or not np.any(coarse):
            return np.zeros(2)
        offset = absolute_peak(coarse) + 1 - end
        # Coarse result is integer-pixel only (MATLAB returns before sub-pixel step);
        # still implausible -> give up with zero shift.
        return offset if np.all(np.abs(offset) <= shift_limit) else np.zeros(2)

    # Sub-pixel refinement: take the 16x16 correlation patch around the peak
    # (MATLAB sample16 = C(xpeak-7:xpeak+8, ypeak-7:ypeak+8)).
    # MATLAB errors if the patch leaves the array; here we keep the integer offset instead.
    if not subpixel:
        return offset
    row, col = peak
    if row < 7 or col < 7 or np.any(peak + 8 >= correlation.shape):
        return offset

    sample = correlation[row - 7 : row + 9, col - 7 : col + 9]
    # Fourier interpolation to 512x512 (32x upsampling) by zero-padding the shifted spectrum;
    # equals MATLAB fftInterpolate(sample16,[512 512]) apart from the constant factor 1024,
    # which does not move the peak.
    spectrum = np.zeros((512, 512), dtype=complex)
    spectrum[248:264, 248:264] = np.fft.fftshift(np.fft.fft2(sample))
    refined = np.fft.ifft2(np.fft.fftshift(spectrum)).real
    # Retain the distinct MATLAB row and column corrections (+31 / +30, then /32).
    # The 30 vs 31 asymmetry is inherited from the MATLAB code; it is a ~1/32 px bias
    # on one axis (see report).
    return offset + (absolute_peak(refined) + 1 - 256 + np.array([31, 30])) / 32


def segment_offsets(
    images,
    background_sigma=REGISTRATION_BACKGROUND_SIGMA,
    smooth_sigma=REGISTRATION_SMOOTH_SIGMA,
    **pair_options,
):
    """Combine the six pairwise measurements into four zero-mean shifts."""
    # Each pair (first<second) contributes +offset to the first segment and -offset to the
    # second: identical to MATLAB A=r21+r31+r41, B=r12+r32+r42, ... with r12=-r21, etc.
    offsets = np.zeros((4, 2))
    # The filtering is pair-independent, so it is done once here instead of inside every r_mn call.
    filtered = images
    if background_sigma:
        filtered = [image - gaussian(image, background_sigma) for image in filtered]
    if smooth_sigma:
        filtered = [gaussian(image, smooth_sigma) for image in filtered]
    for first, second in combinations(range(4), 2):
        offset = pair_offset(filtered[second], filtered[first], **pair_options)
        offsets[first] += offset
        offsets[second] -= offset

    # MATLAB solves M*r = [A B C D] with pinv(M), M = 4I - ones. A+B+C+D = 0 by construction,
    # and on zero-sum vectors M acts as 4*I, so pinv(M)*v = v/4.
    # Return (column, row) for the MATLAB shift logs and translation offsets.
    return offsets[:, ::-1] / 4


def integrate_dpc(images, kx, ky, norm_squared, rotation=0.0):
    # = MATLAB iDPCfft/iDPC. Order of segments matters (img1..img4 = detector quadrants).
    img1, img2, img3, img4 = images
    grad_x = img2 - img1 + img3 - img4
    grad_y = img1 + img2 - img3 - img4
    if rotation:
        # MATLAB: gradx*cos(a) - grady*sin(a), gradx*sin(a) + grady*cos(a)
        cos, sin = np.cos(np.radians(rotation)), np.sin(np.radians(rotation))
        grad_x, grad_y = grad_x * cos - grad_y * sin, grad_x * sin + grad_y * cos
    fft = np.fft

    spectrum_x = fft.ifftshift(fft.fft2(fft.fftshift(grad_x)))
    spectrum_y = fft.ifftshift(fft.fft2(fft.fftshift(grad_y)))
    # (kx*Fx + ky*Fy) / (2*pi*i*|k|^2); the (norm>=1e-9) mask mirrors MATLAB's (1-(|k|^2<1e-9)).
    spectrum = (kx * spectrum_x + ky * spectrum_y * (norm_squared >= 1e-9))
    spectrum /= 2j * np.pi * norm_squared
    return fft.ifftshift(fft.ifft2(fft.fftshift(spectrum))).real


def translate_segments(images, offsets):
    """Apply the negative of each logged (column, row) offset."""
    # = MATLAB imtranslate(img, -offset) with linear interpolation and zero fill.
    # "grid-constant" blends with zeros at the border, which should match imwarp padding
    # (cannot be confirmed without MATLAB; the effect is limited to the outer ~1 px).
    return [
        ndimage.shift(image, -offset[::-1], order=1, mode="grid-constant", cval=0)
        for image, offset in zip(images, offsets)
    ]


def calculate_contrasts(
    images,
    *,
    background_sigma=REGISTRATION_BACKGROUND_SIGMA,
    smooth_sigma=REGISTRATION_SMOOTH_SIGMA,
    extra_offsets=PI_DPC_EXTRA_OFFSETS,
    shift_limit=SHIFT_LIMIT,
    template_fraction=TEMPLATE_FRACTION,
    coarse_sigma=COARSE_SIGMA,
    subpixel=True,
    idpc_sigma=IDPC_HIGHPASS_SIGMA,
    pidpc_sigma=PIDPC_SMOOTH_SIGMA,
    rotation=ROTATION,
):
    nx, ny = images[0].shape
    # Frequency grids: MATLAB ((1:n)-(1+n)/2)/n along dim 1 (x) and 2 (y).
    # Keep MATLAB's centered grid, including its half-bin positions for even sizes.
    kx = ((np.arange(nx) - (nx - 1) / 2) / nx)[:, None]
    ky = ((np.arange(ny) - (ny - 1) / 2) / ny)[None, :]
    norm_squared = kx**2 + ky**2
    norm_squared[norm_squared == 0] = 1e-6

    # 1. registration (MATLAB deshift)
    offsets = segment_offsets(
        images, background_sigma, smooth_sigma,
        shift_limit=shift_limit, template_fraction=template_fraction,
        coarse_sigma=coarse_sigma, subpixel=subpixel,
    )
    # 2. segments with measured shift removed / with additional +-1 px parallax shifts
    shifted = translate_segments(images, offsets)
    extra_shifted = translate_segments(images, offsets + extra_offsets)
    # 3. integrations: raw (iDPC), corrected (iDPC1), and the extra-shifted one (iDPC11 in MATLAB)
    raw_idpc = integrate_dpc(images, kx, ky, norm_squared, rotation)
    corrected_idpc = integrate_dpc(shifted, kx, ky, norm_squared, rotation)
    residual = raw_idpc - corrected_idpc          # MATLAB iDPC2 = iDPC - iDPC1
    parallax = corrected_idpc - integrate_dpc(extra_shifted, kx, ky, norm_squared, rotation)  # MATLAB DiDPC1
    # Final contrasts (cropping is done later, in process_ring).
    return {
        # high-pass (0 = keep the low frequencies)
        "iDPC": raw_idpc - gaussian(raw_idpc, idpc_sigma) if idpc_sigma else raw_idpc,
        "iDPC1": corrected_idpc - corrected_idpc.mean(),           # mean removed only
        "iDPC2": residual - residual.mean(),
        # MATLAB iDPC11tilt; sigma 0 = no smoothing
        "piDPC1": (
            gaussian(parallax - parallax.mean(), pidpc_sigma)
            if pidpc_sigma else parallax - parallax.mean()
        ),
        "pBF": np.mean(shifted, axis=0),                           # MATLAB sum_deshifted
    }, offsets


def read_projection(path):
    # Validates that the file is one real 2-D image with standard axis order.
    with mrcfile.open(path) as mrc:
        data = mrc.data
        if data.ndim == 3 and data.shape[0] == 1:
            data = data[0]

        if data.ndim != 2 or np.iscomplexobj(data):
            raise ValueError(f"{path}: expected one real projection")
        if tuple(int(mrc.header[axis]) for axis in ("mapc", "mapr", "maps")) != (1, 2, 3):
            raise ValueError(f"{path}: expected standard MRC axis order (MAPC/MAPR/MAPS = 1/2/3)")

        # mrcfile reads (y, x). MatTomo presents these projections as (x, y).
        return data.T.astype(np.float64), (float(mrc.voxel_size.x), float(mrc.voxel_size.y))


def process_tilt(paths, crop, names, do_dpc, contrast_options):
    """Worker: read the 4 segments of ONE tilt and return its cropped contrasts.

    Runs in a separate process when --jobs > 1. It touches no shared state: it writes no
    file and no log. Everything (contrasts, shifts, shape, pixel size) goes back to the
    main process, which does all writing in tilt order. That is why no locking or
    intermediate files are needed.
    """
    top, bottom, left, right = crop
    # Internal arrays are (x, y). The margins are given in the saved (y, x) view.
    crop_slice = np.s_[left : -right or None, top : -bottom or None]
    images, pixel_size = [], None
    for path in paths:
        image, size = read_projection(path)
        if not images:
            pixel_size = size
            if image.shape[0] - left - right <= 0 or image.shape[1] - top - bottom <= 0:
                raise ValueError(f"{path}: crop leaves no pixels in the projection")
        if images and image.shape != images[0].shape:
            raise ValueError(f"{path}: projection shape differs within this tilt")
        if not np.allclose(size, pixel_size, atol=1e-6, rtol=1e-5):
            raise ValueError(f"{path}: pixel size differs within this tilt")
        if not np.isfinite(image).all():
            raise ValueError(f"{path}: projection contains NaN or infinity")
        images.append(image)

    # sBF: plain mean of the unshifted segments (MATLAB sum_noshifted)
    contrasts = {"sBF": np.mean(images, axis=0)}
    offsets = None
    if do_dpc:
        dpc, offsets = calculate_contrasts(images, **contrast_options)
        contrasts.update(dpc)
    # float32 + (y, x) here = exactly what the stack stores, and less data to send back.
    cropped = {name: contrasts[name][crop_slice].T.astype(np.float32) for name in names}
    return {"shape": images[0].shape, "pixel_size": pixel_size, "contrasts": cropped, "offsets": offsets}


def ordered_results(executor, function, items, window):
    """Yield function(item) for every item, IN ORDER, keeping at most `window` tilts in flight."""
    if executor is None:                       # --jobs 1: plain serial loop, no processes
        for item in items:
            yield function(item)
        return
    pending = deque()
    for item in items:
        pending.append(executor.submit(function, item))
        if len(pending) >= window:
            yield pending.popleft().result()   # waits for the OLDEST tilt, so order is preserved
    while pending:
        yield pending.popleft().result()


def process_ring(tilt_files, outputs, shift_log, log, *, crop, contrast_options, executor=None, window=1):
    # Processes one ring over all tilts and writes its stacks + shift log.
    # The tilts are computed by process_tilt (in parallel if an executor is given); this
    # function, running only in the main process, writes the log, the shift log and the
    # stacks, always in tilt order.
    # Output is written to a temporary directory first and moved into place at the end,
    # so a failed run does not leave half-written stacks.
    top, bottom, left, right = crop
    output_dir = next(iter(outputs.values())).parent
    do_dpc = shift_log is not None
    worker = partial(
        process_tilt, crop=crop, names=tuple(outputs), do_dpc=do_dpc, contrast_options=contrast_options
    )
    with TemporaryDirectory(prefix=".panther_xDPC_", dir=output_dir) as temporary:
        temp_dir = Path(temporary)
        with ExitStack() as stack:
            if do_dpc:
                shifts = stack.enter_context((temp_dir / shift_log.name).open("w"))
                columns = [f"Segment {n}{axis}" for n in range(1, 5) for axis in ("x", "y")]
                shifts.write("\t".join(["tilt", "angle", *columns]) + "\n")

            stacks = {}
            results = ordered_results(executor, worker, [paths for _, paths in tilt_files], window)
            for index, ((angle, paths), result) in enumerate(zip(tilt_files, results)):
                print(f"{paths[0].name} ({index + 1}/{len(tilt_files)})", flush=True)
                for path in paths:
                    log.write(f"{path}\n")

                if index == 0:
                    first_shape, expected_size = result["shape"], result["pixel_size"]
                    stack_shape = (len(tilt_files), *next(iter(result["contrasts"].values())).shape)
                    for name, output_path in outputs.items():
                        mrc = stack.enter_context(mrcfile.new_mmap(
                            temp_dir / output_path.name, shape=stack_shape, mrc_mode=2,
                        ))
                        mrc.set_image_stack()
                        mrc.voxel_size = (*expected_size, expected_size[1])
                        stacks[name] = mrc
                if result["shape"] != first_shape:
                    raise ValueError(f"{paths[0]}: projection shape differs within this ring")
                if not np.allclose(result["pixel_size"], expected_size, atol=1e-6, rtol=1e-5):
                    raise ValueError(f"{paths[0]}: pixel size differs within this ring")

                if do_dpc:
                    values = "\t".join(f"{value:.6f}" for value in result["offsets"].ravel())
                    shifts.write(f"{index + 1}\t{angle}\t{values}\n")
                for name, mrc in stacks.items():
                    mrc.data[index] = result["contrasts"][name]

            for mrc in stacks.values():
                mrc.update_header_stats()

        for path in outputs.values():
            (temp_dir / path.name).replace(path)
            log.write(f"Wrote {path}\n")
        if do_dpc:
            (temp_dir / shift_log.name).replace(shift_log)


def available_cpus():
    """CPUs this process may use (respects taskset/cgroup/SLURM limits where the OS reports them)."""
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:                     # macOS / Windows
        return os.cpu_count() or 1


def tilt_value(text):
    """Argparse type for the tilt options: an integer number of degrees, or 'auto' (= None)."""
    if text.strip().lower() in ("", "auto"):
        return None
    try:
        return int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not an integer or 'auto'") from None


def find_tilt_angles(directory, prefix, token):
    """Tilt angles of all <prefix>_<token>1_tilt<angle>.mrc files in a directory (sorted, distinct)."""
    pattern = re.compile(rf"{re.escape(prefix)}_{re.escape(token)}1_tilt(-?\d+)\.mrc")
    angles = set()
    for path in Path(directory).iterdir():
        match = pattern.fullmatch(path.name)
        if match:
            angles.add(int(match.group(1)))
    return sorted(angles)


def detect_step(angles):
    """Most common difference between neighbouring angles (1 if there is only one angle)."""
    differences = [b - a for a, b in zip(angles, angles[1:])]
    return Counter(differences).most_common(1)[0][0] if differences else 1


class ConfigError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    """ArgumentParser that can run in "config mode".

    In config mode all defaults are dropped, so parsing the tokens made from a config file
    yields ONLY the values that the file actually sets, already converted and validated by
    the very same argparse definitions as the command line. Errors raise ConfigError.
    """

    def __init__(self, *args, config_mode=False, **kwargs):
        self.config_mode = config_mode   # must exist before super().__init__ adds -h
        if config_mode:
            kwargs["argument_default"] = argparse.SUPPRESS
        super().__init__(*args, **kwargs)

    def add_argument(self, *args, **kwargs):
        if self.config_mode:
            kwargs.pop("default", None)
        return super().add_argument(*args, **kwargs)

    def error(self, message):
        if self.config_mode:
            raise ConfigError(message)
        super().error(message)


def build_parser(config_mode=False):
    parser = _Parser(
        description=__doc__.splitlines()[0],
        epilog="Precedence: command line > config file (-c) > built-in defaults. "
               "--write-config prints or saves the effective settings as a config file.",
        config_mode=config_mode,
    )
    parser.add_argument(
        "seed", type=Path, nargs="?",
        help="filename used to determine the input prefix (or set 'seed' in the config file)",
    )
    parser.add_argument("--work-directory", type=Path, default=Path.cwd(), help="output directory")
    parser.add_argument(
        "--first-tilt", default=None, type=tilt_value, metavar="DEG",
        help="first tilt in degrees (default: auto = smallest tilt found in the file names)",
    )
    parser.add_argument(
        "--last-tilt", default=None, type=tilt_value, metavar="DEG",
        help="last tilt in degrees (default: auto = largest tilt found in the file names)",
    )
    parser.add_argument(
        "--step-tilt", default=None, type=tilt_value, metavar="DEG",
        help="tilt step in degrees (default: auto = detected from the file names; ascending "
             "unless first > last, in which case the step is negative)",
    )
    parser.add_argument(
        "--rings", nargs="+", choices=RINGS, default=list(RINGS), metavar="RING",
        help="detector rings to reconstruct, any of %s (default: all three)" % ", ".join(RINGS),
    )
    parser.add_argument(
        "--bf-disk", choices=RINGS, default="DF_Outer",
        help="last ring (in the order BF_Inner, DF_Inner, DF_Outer) that gets the DPC contrasts "
             "(default DF_Outer = all selected rings). Rings after it only get sBF.",
    )
    parser.add_argument(
        "--seed-suffix", default=SEED_SUFFIX,
        help="end of the seed filename, removed to get the prefix; any tilt number may stand in "
             "place of 000, so any tilt image of the BF ring, channel 1 can be the seed "
             "(default %(default)s)",
    )
    parser.add_argument(
        "--ring-token", action="append", nargs=2, metavar=("LABEL", "TOKEN"), default=[],
        help="override the filename token of a ring, e.g. --ring-token BF_Inner BF-S_Inner; "
             "repeat per ring (to SELECT rings use --rings)",
    )
    parser.add_argument(
        "--outputs", nargs="+", choices=ALL_OUTPUTS, default=list(ALL_OUTPUTS), metavar="OUTPUT",
        help="contrasts to write, any of %s (default: all six)" % ", ".join(ALL_OUTPUTS),
    )
    parser.add_argument(
        "--jobs", "-j", type=int, default=1, metavar="N",
        help="number of tilts processed in parallel (default 1 = serial; 0 = all available CPUs). "
             "Memory use grows with N: each worker holds the 4 segments of one tilt plus temporaries",
    )
    parser.add_argument(
        "--log-name", default="YourLogFile.txt",
        help="name of the run log in the work directory (default %(default)s)",
    )
    parser.add_argument(
        "--crop", nargs="+", type=int, default=CROP, metavar="PIXELS",
        help="one margin for all sides or TOP BOTTOM LEFT RIGHT (default: 8 on each side)",
    )
    parser.add_argument(
        "--pi-dpc-offset", action="append", nargs=3, metavar=("SEGMENT", "DX", "DY"), default=[],
        help="override an extra piDPC1 offset in pixels for a segment (1–4); repeat per segment",
    )
    parser.add_argument(
        "--registration-background-sigma", type=float, default=REGISTRATION_BACKGROUND_SIGMA,
        help="shift-estimation background sigma in pixels (default %(default)s, 0 to skip)",
    )
    parser.add_argument(
        "--registration-smooth-sigma", type=float, default=REGISTRATION_SMOOTH_SIGMA,
        help="shift-estimation smoothing sigma in pixels (default %(default)s, 0 to skip)",
    )
    parser.add_argument(
        "--shift-limit", type=float, default=SHIFT_LIMIT,
        help="largest plausible segment shift in pixels (default %(default)s)",
    )
    parser.add_argument(
        "--template-fraction", type=float, default=TEMPLATE_FRACTION,
        help="registration template margin as a fraction of image size, 0-0.5 (default %(default)s)",
    )
    parser.add_argument(
        "--coarse-sigma", type=float, default=COARSE_SIGMA,
        help="blur sigma of the fallback coarse registration in pixels (default %(default)s)",
    )
    parser.add_argument(
        "--subpixel", action=argparse.BooleanOptionalAction, default=True,
        help="Fourier sub-pixel refinement of the shifts (default on; --no-subpixel = integer-pixel shifts only)",
    )
    parser.add_argument(
        "--idpc-highpass-sigma", type=float, default=IDPC_HIGHPASS_SIGMA,
        help="iDPC high-pass sigma in pixels (default %(default)s, 0 = none)",
    )
    parser.add_argument(
        "--pidpc-smooth-sigma", type=float, default=PIDPC_SMOOTH_SIGMA,
        help="piDPC1 smoothing sigma in pixels (default %(default)s, 0 = none)",
    )
    parser.add_argument(
        "--rotation", type=float, default=ROTATION,
        help="rotate the DPC vector by this angle in degrees before integration (default %(default)s)",
    )
    if not config_mode:
        parser.add_argument(
            "-c", "--config", type=Path, metavar="FILE",
            help="read options from this config file; options given on the command line override it",
        )
        parser.add_argument(
            "--write-config", nargs="?", const="-", metavar="FILE",
            help="write the effective settings (defaults + config + command line) as a config file "
                 "to FILE, or to the screen if no FILE is given, and exit without processing",
        )
    return parser


def config_defaults(path):
    """Read an INI config file and return {argparse dest: value} for the keys it sets.

    [options]         key = value(s)   (the option name without the leading --)
    [ring-token]      BF_Inner = BF-S_Inner
    [pi-dpc-offset]   1 = 1 -1         (segment = DX DY)
    Lists are space-separated. Empty values are ignored. Full-line comments start with # or ;.
    """
    config = configparser.ConfigParser(interpolation=None)
    config.optionxform = str   # keep the case of ring labels
    try:
        with open(path) as handle:
            config.read_file(handle)
    except configparser.Error as error:
        raise ConfigError(str(error).replace("\n", " ")) from None
    parser = build_parser(config_mode=True)
    valid = {a.dest.replace("_", "-"): a for a in parser._actions if a.dest != "help"}
    sections = {"options", "ring-token", "pi-dpc-offset"}
    unknown = set(config.sections()) - sections
    if unknown:
        raise ConfigError(f"unknown section {sorted(unknown)[0]!r}; use {', '.join(sorted(sections))}")

    positional, tokens = [], []
    if "options" in config:
        for key, value in config["options"].items():
            if key not in valid or key in ("ring-token", "pi-dpc-offset"):
                raise ConfigError(
                    f"unknown key {key!r} in [options]; valid keys: "
                    + ", ".join(sorted(k for k in valid if k not in ("ring-token", "pi-dpc-offset")))
                )
            action = valid[key]
            if not value.strip():
                continue
            if action.nargs is None and action.option_strings and not isinstance(
                action, argparse.BooleanOptionalAction
            ):
                # single value (a path, a number, ...): take the whole text, spaces included;
                # optional surrounding quotes are removed
                tokens += [f"--{key}", value.strip().strip("\"'")]
            elif not action.option_strings:                      # the seed (a single path)
                positional = [value.strip().strip("\"'")]
            elif isinstance(action, argparse.BooleanOptionalAction):
                flag = value.strip().lower()
                if flag not in ("true", "false", "yes", "no", "on", "off", "1", "0"):
                    raise ConfigError(f"{key} must be true or false, not {value!r}")
                tokens.append(f"--{key}" if flag in ("true", "yes", "on", "1") else f"--no-{key}")
            else:
                try:
                    tokens += [f"--{key}", *shlex.split(value)]
                except ValueError as error:
                    raise ConfigError(f"{key}: {error}") from None
    for section, option in (("ring-token", "--ring-token"), ("pi-dpc-offset", "--pi-dpc-offset")):
        if section in config:
            for key, value in config[section].items():
                if value.strip():
                    tokens += [option, key, *shlex.split(value)]
    try:
        return vars(parser.parse_args(positional + tokens))
    except ConfigError as error:
        raise ConfigError(f"{error} (check the corresponding line)") from None


def write_config(args, parser, destination):
    """Write the effective settings as a config file that -c can read back."""
    def text(value):
        if value is None:
            return ""
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (list, tuple)):
            return " ".join(text(item) for item in value)
        if value == Path.cwd():
            return "."   # the default "current directory", kept relative so the file is portable
        return str(value)

    lines = [
        "# Configuration for panther_xDPC.py. Read it with:  python panther_xDPC.py -c this_file.cfg",
        "# Options given on the command line override the values here.",
        "# Lists are space-separated. Leave a value empty to use the built-in default.",
        "", "[options]",
    ]
    skip = {"help", "config", "write_config", "ring_token", "pi_dpc_offset"}
    for action in parser._actions:
        if action.dest in skip:
            continue
        help_text = (action.help or "") % {"default": getattr(args, action.dest)}
        lines += [""] + textwrap.wrap(help_text, 90, initial_indent="# ", subsequent_indent="# ")
        lines.append(f"{action.dest.replace('_', '-')} = {text(getattr(args, action.dest))}")

    tokens = dict(RINGS)
    tokens.update({label: token for label, token in args.ring_token})
    lines += ["", "[ring-token]", "# filename token of each ring (the channel number 1-4 is appended)"]
    lines += [f"{label} = {token}" for label, token in tokens.items()]
    offsets = {str(n + 1): f"{dx:g} {dy:g}" for n, (dx, dy) in enumerate(PI_DPC_EXTRA_OFFSETS)}
    offsets.update({segment: f"{float(dx):g} {float(dy):g}" for segment, dx, dy in args.pi_dpc_offset})
    lines += ["", "[pi-dpc-offset]", "# extra piDPC1 shift in pixels (DX DY) of each detector segment 1-4"]
    lines += [f"{segment} = {value}" for segment, value in sorted(offsets.items())]
    output = "\n".join(lines) + "\n"
    if destination == "-":
        print(output, end="")
    else:
        Path(destination).write_text(output)
        print(f"Wrote {destination}")


def main():
    # Pre-parse only -c, so the config can supply the defaults of the real parser:
    # command line > config file > built-in defaults.
    pre = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    pre.add_argument("-c", "--config", type=Path)
    config_path = pre.parse_known_args()[0].config
    parser = build_parser()
    if config_path is not None:
        try:
            parser.set_defaults(**config_defaults(config_path))
        except (ConfigError, OSError) as error:
            parser.error(f"config file {config_path}: {error}")
    args = parser.parse_args()
    if args.write_config is not None:
        write_config(args, parser, args.write_config)
        return
    if args.seed is None:
        parser.error("the seed filename is required (on the command line or as 'seed' in the config file)")
    # Accept any tilt number in place of "tilt000" in the suffix.
    suffix_match = args.seed_suffix and re.search(
        re.escape(args.seed_suffix).replace("tilt000", r"tilt-?\d+") + "$", args.seed.name
    )
    if not suffix_match:
        parser.error(
            f"the seed filename must end like {args.seed_suffix!r} "
            "(any tilt number is accepted in place of 000)"
        )
    prefix = args.seed.name[:suffix_match.start()]

    rings = RINGS.copy()
    for label, token in args.ring_token:
        if label not in rings:
            parser.error(f"unknown ring label {label!r}; choose from {', '.join(rings)}")
        if not token or "/" in token or "\\" in token:
            parser.error("--ring-token TOKEN must be a nonempty filename token without path separators")
        rings[label] = token
    if len(set(rings.values())) != len(rings):
        parser.error("ring filename tokens must be distinct")

    crop = tuple(args.crop)
    if len(crop) not in (1, 4) or any(margin < 0 for margin in crop):
        parser.error("--crop takes one or four nonnegative integer margins")
    if len(crop) == 1:
        crop *= 4

    extra_offsets = PI_DPC_EXTRA_OFFSETS.astype(float)
    for segment_text, dx_text, dy_text in args.pi_dpc_offset:
        try:
            segment = int(segment_text)
            dx, dy = float(dx_text), float(dy_text)
        except ValueError:
            parser.error("--pi-dpc-offset requires an integer segment and two numeric offsets")
        if not 1 <= segment <= 4 or not (isfinite(dx) and isfinite(dy)):
            parser.error("--pi-dpc-offset requires segment 1–4 and finite offsets")
        extra_offsets[segment - 1] = (dx, dy)

    background_sigma = args.registration_background_sigma
    smooth_sigma = args.registration_smooth_sigma
    if any(not isfinite(sigma) or sigma < 0 for sigma in (background_sigma, smooth_sigma)):
        parser.error("registration sigmas must be finite and nonnegative")
    if not (isfinite(args.shift_limit) and args.shift_limit > 0):
        parser.error("--shift-limit must be positive")
    if not 0 < args.template_fraction < 0.5:
        parser.error("--template-fraction must be between 0 and 0.5")
    for name in ("coarse_sigma", "idpc_highpass_sigma", "pidpc_smooth_sigma"):
        value = getattr(args, name)
        if not isfinite(value) or value < 0:
            parser.error(f"--{name.replace('_', '-')} must be finite and nonnegative")
    if args.coarse_sigma == 0:
        parser.error("--coarse-sigma must be positive")
    if args.jobs < 0:
        parser.error("--jobs must be 0 (all CPUs) or a positive number")
    if not isfinite(args.rotation):
        parser.error("--rotation must be finite")
    contrast_options = {
        "background_sigma": background_sigma,
        "smooth_sigma": smooth_sigma,
        "extra_offsets": extra_offsets,
        "shift_limit": args.shift_limit,
        "template_fraction": args.template_fraction,
        "coarse_sigma": args.coarse_sigma,
        "subpixel": args.subpixel,
        "idpc_sigma": args.idpc_highpass_sigma,
        "pidpc_sigma": args.pidpc_smooth_sigma,
        "rotation": args.rotation,
    }

    # Tilt series: anything not given on the command line / config is read from the file names
    # (<prefix>_<token>1_tilt<angle>.mrc of the first selected ring, in the seed's folder).
    first_tilt, last_tilt, step_tilt = args.first_tilt, args.last_tilt, args.step_tilt
    found = None
    if None in (first_tilt, last_tilt, step_tilt):
        scan_token = next(token for ring, token in rings.items() if ring in args.rings)
        directory = args.seed.parent
        try:
            found = find_tilt_angles(directory, prefix, scan_token)
        except OSError as error:
            parser.error(f"cannot look for tilt images: {error}")
        if not found:
            parser.error(
                f"no files named {prefix}_{scan_token}1_tilt<angle>.mrc found in {directory}; "
                "check the seed file, or give --first-tilt/--last-tilt/--step-tilt"
            )
        if first_tilt is None:
            first_tilt = found[0]
        if last_tilt is None:
            last_tilt = found[-1]
        if step_tilt is None:
            step_tilt = detect_step(found) * (1 if first_tilt <= last_tilt else -1)
    span = last_tilt - first_tilt
    if step_tilt == 0 or span % step_tilt or span // step_tilt < 0:
        hint = " (descending series need a negative step, e.g. --step-tilt -2)" if span * step_tilt < 0 else ""
        parser.error("tilt step must reach the last tilt exactly from the first tilt" + hint)
    # Same tilt list as MATLAB first:step:last (negative steps work too).
    angles = [first_tilt + i * step_tilt for i in range(span // step_tilt + 1)]
    if found is not None:
        missing = [angle for angle in angles if angle not in found]
        if missing:
            parser.error(
                f"no tilt image for {missing[:10]}{' ...' if len(missing) > 10 else ''} "
                f"in the series {first_tilt} to {last_tilt}, step {step_tilt}"
            )
        unused = [angle for angle in found if angle not in angles]
        if unused:
            print(f"Note: tilt images not part of the series are ignored: {unused}", flush=True)
    print(
        f"Tilt series: {first_tilt} to {last_tilt}, step {step_tilt}, {len(angles)} images"
        + (" (read from the file names)" if found is not None else ""),
        flush=True,
    )

    # Workers = requested jobs (0 = all CPUs), never more than there are tilts.
    jobs = max(1, min(args.jobs or available_cpus(), len(angles)))

    # Input name: <prefix>_<token><channel>_tilt<angle:03d>.mrc (e.g. tilt-06, tilt000, tilt006)
    # Output name: <prefix>_<token>_<contrast>.mrc, same as MATLAB.
    ring_jobs = []
    last_dpc_ring = tuple(rings).index(args.bf_disk)
    requested = set(args.outputs)
    for index, (ring, token) in enumerate(rings.items()):
        if ring not in args.rings:
            continue   # ring not selected: its files are not even looked for
        tilt_files = [
            (angle, [
                args.seed.with_name(f"{prefix}_{token}{channel}_tilt{angle:03d}.mrc")
                for channel in range(1, 5)
            ])
            for angle in angles
        ]
        for _, paths in tilt_files:
            for path in paths:
                if not path.is_file():
                    parser.error(f"missing input projection: {path}")

        # DPC contrasts only for rings up to --bf-disk (MATLAB: caseno <= lastno_iDPC) and only
        # if at least one of them was requested; otherwise the registration is skipped.
        wanted_dpc = [name for name in DPC_OUTPUTS if name in requested]
        do_dpc = index <= last_dpc_ring and bool(wanted_dpc)
        names = [name for name in ALL_OUTPUTS if name in requested and (do_dpc or name == "sBF")]
        if not names:
            continue   # nothing to write for this ring (e.g. DPC-only request beyond --bf-disk)
        outputs = {
            name: args.work_directory / f"{prefix}_{token}_{name}.mrc"
            for name in names
        }
        shift_log = args.work_directory / f"{ring}_shifts.log" if do_dpc else None
        ring_jobs.append((tilt_files, outputs, shift_log))

    if not ring_jobs:
        parser.error("nothing to do: the --rings/--outputs/--bf-disk combination selects no output")

    # One pool for the whole run (workers are reused across rings). jobs == 1 -> no pool at all.
    executor = ProcessPoolExecutor(max_workers=jobs) if jobs > 1 else None
    try:
        args.work_directory.mkdir(parents=True, exist_ok=True)
        with (args.work_directory / args.log_name).open("w") as log:
            log.write(f"Input pattern: {args.seed}\nTilt angles: {angles}\nWorkers: {jobs}\n")
            for tilt_files, outputs, shift_log in ring_jobs:
                process_ring(
                    tilt_files, outputs, shift_log, log,
                    crop=crop, contrast_options=contrast_options,
                    executor=executor, window=2 * jobs,   # a small queue keeps all workers busy
                )
    except (OSError, ValueError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
    finally:
        if executor is not None:
            executor.shutdown(cancel_futures=True)   # on an error, do not start the remaining tilts


if __name__ == "__main__":
    main()
