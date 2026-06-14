"""DEM denoising utilities extracted from calculations.py."""

import os

import numpy as np
import rasterio
from pyproj import CRS
from pyproj.aoi import AreaOfInterest
from pyproj.database import query_utm_crs_info


def get_utm_crs(lat, lon):
    """Получить UTM CRS на основе координат."""
    utm_crs_list = query_utm_crs_info(
        datum_name="WGS 84",
        area_of_interest=AreaOfInterest(
            west_lon_degree=lon,
            south_lat_degree=lat,
            east_lon_degree=lon,
            north_lat_degree=lat,
        ),
    )
    utm_crs = CRS.from_epsg(utm_crs_list[0].code)
    return utm_crs


def denoise_dem_wbt(
    dem_path,
    output_path=None,
    filter_size=11,
    norm_diff=15.0,
    num_iter=3,
    method="feature_preserving",
    filterx=11,
    filtery=11,
    threshold=2.0,
    tv_weight=0.15,
    tv_iterations=50,
    nlm_h=10.0,
    nlm_template_window_size=7,
    nlm_search_window_size=21,
    wavelet_name="db2",
    wavelet_level=2,
    wavelet_threshold_mode="soft",
    pm_iterations=20,
    pm_kappa=30.0,
    pm_gamma=0.15,
    bilateral_sigma_dist=0.75,
    bilateral_sigma_int=1.0,
    gaussian_sigma=0.75,
):
    """
    Denoise DEM using WhiteboxTools filters.

    IMPORTANT: Automatically reprojects to UTM before denoising for accurate metric calculations,
    then reprojects back to original CRS. This ensures denoising works correctly regardless of
    input coordinate system.

    Args:
        dem_path: Path to input DEM GeoTIFF file (any CRS)
        output_path: Path for output denoised DEM (if None, creates temp file in same dir)
        filter_size: Filter size for feature-preserving method (default=11)
        norm_diff: Maximum normal vector difference in degrees (default=15.0)
        num_iter: Number of feature-preserving iterations (default=3)
        method: Denoising method ('feature_preserving', 'adaptive', 'total_variation', 'non_local_means', 'wavelet', 'anisotropic_diffusion', 'bilateral', or 'gaussian')
        filterx: Adaptive filter x-window size (default=11)
        filtery: Adaptive filter y-window size (default=11)
        threshold: Adaptive filter threshold (default=2.0)
        tv_weight: TV denoising weight for total_variation method (default=0.15)
        tv_iterations: Number of TV iterations for total_variation method (default=50)
        nlm_h: Strength for non_local_means denoising (default=10.0)
        nlm_template_window_size: Template patch size for non_local_means (default=7)
        nlm_search_window_size: Search window size for non_local_means (default=21)
        wavelet_name: Wavelet family for wavelet denoising (default='db2')
        wavelet_level: Decomposition level for wavelet denoising (default=2)
        wavelet_threshold_mode: Threshold mode for wavelet denoising ('soft' or 'hard', default='soft')
        pm_iterations: Number of Perona-Malik diffusion iterations (default=20)
        pm_kappa: Perona-Malik conduction parameter controlling edge sensitivity (default=30.0)
        pm_gamma: Perona-Malik time-step parameter, should be <= 0.25 for stability (default=0.15)
        bilateral_sigma_dist: Bilateral spatial sigma for method='bilateral' (default=0.75)
        bilateral_sigma_int: Bilateral intensity sigma for method='bilateral' (default=1.0)
        gaussian_sigma: Gaussian sigma for method='gaussian' (default=0.75)

    Returns:
        Path to denoised DEM file (in original CRS)

    Example:
        >>> denoised_path = denoise_dem_wbt('srtm.tif', 'srtm_denoised.tif')
        >>> # Use denoised DEM for terrain calculations
        >>> terrain = calculate_terrain_attributes(denoised_path, ['slope', 'curvature'])
    """

    def _denoise_chambolle_tv(image, weight=0.15, iterations=50):
        image = image.astype(np.float64)
        px = np.zeros_like(image)
        py = np.zeros_like(image)
        tau = 0.125
        for _ in range(iterations):
            gradx = np.roll(image, -1, axis=1) - image
            grady = np.roll(image, -1, axis=0) - image
            px_new = px + (tau / weight) * gradx
            py_new = py + (tau / weight) * grady
            norm_new = np.maximum(1.0, np.sqrt(px_new**2 + py_new**2))
            px = px_new / norm_new
            py = py_new / norm_new
            div_p = (px - np.roll(px, 1, axis=1)) + (py - np.roll(py, 1, axis=0))
            image = image + weight * div_p
        return image

    def _denoise_wavelet(
        image,
        pywt_module,
        wavelet_name="db2",
        wavelet_level=2,
        threshold_mode="soft",
    ):
        wavelet_obj = pywt_module.Wavelet(wavelet_name)
        max_level = pywt_module.dwt_max_level(min(image.shape), wavelet_obj.dec_len)
        level = max(1, min(int(wavelet_level), int(max_level))) if max_level > 0 else 1
        coeffs = pywt_module.wavedec2(image, wavelet=wavelet_obj, level=level)
        cA, detail_coeffs = coeffs[0], coeffs[1:]
        sigma = 0.0
        if detail_coeffs:
            hh = detail_coeffs[-1][2]
            if hh.size:
                sigma = float(np.median(np.abs(hh)) / 0.6745)
        threshold = sigma * np.sqrt(2.0 * np.log(image.size)) if sigma > 0 else 0.0
        denoised_details = [
            tuple(pywt_module.threshold(c, value=threshold, mode=threshold_mode) for c in detail)
            for detail in detail_coeffs
        ]
        denoised = pywt_module.waverec2([cA] + denoised_details, wavelet=wavelet_obj)
        return denoised[: image.shape[0], : image.shape[1]]

    def _anisotropic_diffusion(image, valid_mask, iterations=20, kappa=30.0, gamma=0.15):
        image = image.astype(np.float64, copy=True)
        valid_mask = valid_mask.astype(bool)
        iterations = max(1, int(iterations))
        gamma = float(gamma)
        if gamma <= 0 or gamma > 0.25:
            raise ValueError("pm_gamma must be in (0, 0.25] for anisotropic_diffusion")
        kappa = max(float(kappa), 1e-8)

        for _ in range(iterations):
            delta_n = np.zeros_like(image)
            delta_s = np.zeros_like(image)
            delta_e = np.zeros_like(image)
            delta_w = np.zeros_like(image)

            pair_n = np.zeros_like(valid_mask)
            pair_s = np.zeros_like(valid_mask)
            pair_e = np.zeros_like(valid_mask)
            pair_w = np.zeros_like(valid_mask)

            pair_n[:-1, :] = valid_mask[:-1, :] & valid_mask[1:, :]
            pair_s[1:, :] = valid_mask[1:, :] & valid_mask[:-1, :]
            pair_e[:, :-1] = valid_mask[:, :-1] & valid_mask[:, 1:]
            pair_w[:, 1:] = valid_mask[:, 1:] & valid_mask[:, :-1]

            delta_n[:-1, :] = image[1:, :] - image[:-1, :]
            delta_s[1:, :] = image[:-1, :] - image[1:, :]
            delta_e[:, :-1] = image[:, 1:] - image[:, :-1]
            delta_w[:, 1:] = image[:, :-1] - image[:, 1:]

            delta_n[~pair_n] = 0.0
            delta_s[~pair_s] = 0.0
            delta_e[~pair_e] = 0.0
            delta_w[~pair_w] = 0.0

            c_n = np.exp(-(delta_n / kappa) ** 2)
            c_s = np.exp(-(delta_s / kappa) ** 2)
            c_e = np.exp(-(delta_e / kappa) ** 2)
            c_w = np.exp(-(delta_w / kappa) ** 2)

            image[valid_mask] += gamma * (
                (c_n * delta_n)[valid_mask]
                + (c_s * delta_s)[valid_mask]
                + (c_e * delta_e)[valid_mask]
                + (c_w * delta_w)[valid_mask]
            )
        return image

    # Convert all paths to absolute paths with forward slashes
    dem_path = os.path.abspath(dem_path).replace('\\', '/')

    # Create output path if not provided
    if output_path is None:
        base_dir = os.path.dirname(dem_path)
        base_name = os.path.splitext(os.path.basename(dem_path))[0]
        output_path = os.path.join(base_dir, f"{base_name}_denoised.tif")

    # Convert output path to absolute with forward slashes
    output_path = os.path.abspath(output_path).replace('\\', '/')

    # Step 1: Check original CRS and reproject to UTM if needed
    temp_utm_input = None
    temp_utm_output = None
    temp_input = None
    original_crs = None
    original_tags = {}

    try:
        with rasterio.open(dem_path) as src:
            original_crs = src.crs
            print(f"  Original DEM CRS: {original_crs}")

            # Preserve original_bounds tags to maintain cropping behavior
            tags = src.tags()
            for key in ['original_lon1', 'original_lat1', 'original_lon2', 'original_lat2']:
                if key in tags:
                    original_tags[key] = tags[key]
            if original_tags:
                print(f"  Preserving original_bounds tags: {original_tags}")

            # Check if CRS is geographic (lat/lon)
            is_geographic = original_crs.is_geographic if original_crs else True

            if is_geographic:
                print("  -> Geographic CRS detected, reprojecting to UTM for accurate denoising...")

                # Get center point for UTM zone calculation
                bounds = src.bounds
                center_lon = (bounds.left + bounds.right) / 2
                center_lat = (bounds.bottom + bounds.top) / 2

                # Get appropriate UTM CRS
                utm_crs = get_utm_crs(center_lat, center_lon)
                print(f"  -> Target UTM CRS: {utm_crs}")

                # Create temporary UTM file
                temp_dir = os.path.dirname(output_path)
                temp_base = os.path.splitext(os.path.basename(dem_path))[0]
                temp_utm_input = os.path.join(temp_dir, f"{temp_base}_utm_temp.tif")
                temp_utm_input = os.path.abspath(temp_utm_input).replace('\\', '/')

                # Reproject to UTM
                from rasterio.warp import calculate_default_transform, reproject, Resampling

                transform, width, height = calculate_default_transform(
                    src.crs, utm_crs, src.width, src.height, *src.bounds
                )

                profile = src.profile.copy()
                profile.update(
                    {
                        'crs': utm_crs,
                        'transform': transform,
                        'width': width,
                        'height': height,
                        'compress': None,
                        'tiled': False,
                    }
                )

                with rasterio.open(temp_utm_input, 'w', **profile) as dst:
                    reproject(
                        source=rasterio.band(src, 1),
                        destination=rasterio.band(dst, 1),
                        src_transform=src.transform,
                        src_crs=src.crs,
                        dst_transform=transform,
                        dst_crs=utm_crs,
                        resampling=Resampling.bilinear,
                    )

                print(f"  [OK] Reprojected to UTM: {temp_utm_input}")
                dem_to_denoise = temp_utm_input

                # Output will also be in UTM temporarily
                temp_utm_output = os.path.join(temp_dir, f"{temp_base}_utm_denoised_temp.tif")
                temp_utm_output = os.path.abspath(temp_utm_output).replace('\\', '/')
                denoise_output = temp_utm_output
            else:
                print("  -> Projected CRS detected, no reprojection needed")
                dem_to_denoise = dem_path
                denoise_output = output_path

        # Step 2: Prepare uncompressed version for WhiteboxTools
        with rasterio.open(dem_to_denoise) as src:
            print(f"  Input DEM compression: {src.profile.get('compress', 'none')}")
            print("  Re-encoding for WhiteboxTools compatibility...")

            # Create temporary file
            temp_dir = os.path.dirname(output_path)
            os.makedirs(temp_dir, exist_ok=True)

            temp_base = os.path.splitext(os.path.basename(dem_to_denoise))[0]
            temp_input = os.path.join(temp_dir, f"{temp_base}_wbt_temp.tif")
            temp_input = os.path.abspath(temp_input).replace('\\', '/')

            # Read data and metadata
            data = src.read()
            profile = src.profile.copy()

            # Set to uncompressed (most compatible)
            profile.update(compress=None, tiled=False)

            # Write uncompressed version
            with rasterio.open(temp_input, 'w', **profile) as dst:
                dst.write(data)

            dem_input_path = temp_input
            print(f"  Temporary uncompressed DEM: {temp_input}")

        # Step 3: Run denoising
        print("Denoising DEM with WhiteboxTools...")
        print(f"  Input: {dem_input_path}")
        print(f"  Output: {denoise_output}")
        print(f"  Method: {method}")

        # Verify input file exists
        if not os.path.exists(dem_input_path):
            raise FileNotFoundError(f"Input DEM file not found: {dem_input_path}")

        if method == "total_variation":
            print(f"  TV weight: {tv_weight}, Iterations: {tv_iterations}")
            with rasterio.open(dem_input_path) as src:
                data = src.read(1).astype(np.float64)
                profile = src.profile.copy()
                nodata = src.nodata
                nodata_mask = np.isnan(data)
                if nodata is not None and not np.isnan(nodata):
                    nodata_mask = nodata_mask | (data == nodata)
                valid_data = data[~nodata_mask]
                fill_value = float(np.mean(valid_data)) if valid_data.size else 0.0
                data[nodata_mask] = fill_value
                denoised = _denoise_chambolle_tv(
                    data,
                    weight=tv_weight,
                    iterations=tv_iterations,
                )
                if nodata is None:
                    denoised[nodata_mask] = np.nan
                else:
                    denoised[nodata_mask] = nodata
                profile.update(dtype="float32", count=1)
                with rasterio.open(denoise_output, "w", **profile) as dst:
                    dst.write(denoised.astype(np.float32), 1)
            result = 0
        elif method == "feature_preserving":
            try:
                from whitebox import WhiteboxTools
            except ImportError:
                raise ImportError(
                    "WhiteboxTools not installed. Install with: pip install whitebox"
                )
            wbt = WhiteboxTools()
            wbt.set_verbose_mode(True)  # Enable verbose mode to see errors
            wbt.set_compress_rasters(False)  # Disable compression for maximum compatibility
            print(
                f"  Filter size: {filter_size}, Norm diff: {norm_diff}°, Iterations: {num_iter}"
            )
            result = wbt.feature_preserving_smoothing(
                dem=dem_input_path,
                output=denoise_output,
                filter=filter_size,
                norm_diff=norm_diff,
                num_iter=num_iter,
            )
        elif method == "adaptive":
            try:
                from whitebox import WhiteboxTools
            except ImportError:
                raise ImportError(
                    "WhiteboxTools not installed. Install with: pip install whitebox"
                )
            wbt = WhiteboxTools()
            wbt.set_verbose_mode(True)  # Enable verbose mode to see errors
            wbt.set_compress_rasters(False)  # Disable compression for maximum compatibility
            print(
                f"  Adaptive window: ({filterx}, {filtery}), Threshold: {threshold}"
            )
            result = wbt.adaptive_filter(
                i=dem_input_path,
                output=denoise_output,
                filterx=filterx,
                filtery=filtery,
                threshold=threshold,
            )
        elif method == "non_local_means":
            try:
                import cv2
            except ImportError:
                raise ImportError(
                    "OpenCV not installed. Install with: pip install opencv-python"
                )
            print(
                "  Non-Local Means: "
                f"h={nlm_h}, template={nlm_template_window_size}, search={nlm_search_window_size}"
            )
            with rasterio.open(dem_input_path) as src:
                data = src.read(1).astype(np.float32)
                profile = src.profile.copy()
                nodata = src.nodata
                nodata_mask = np.isnan(data)
                if nodata is not None and not np.isnan(nodata):
                    nodata_mask = nodata_mask | (data == nodata)
                valid_data = data[~nodata_mask]
                fill_value = float(np.mean(valid_data)) if valid_data.size else 0.0
                work_data = data.copy()
                work_data[nodata_mask] = fill_value
                if valid_data.size:
                    valid_min = float(np.min(valid_data))
                    valid_max = float(np.max(valid_data))
                    if valid_max > valid_min:
                        scaled = np.clip(
                            (work_data - valid_min) / (valid_max - valid_min), 0.0, 1.0
                        )
                        image_uint8 = (scaled * 255.0).astype(np.uint8)
                        denoised_uint8 = cv2.fastNlMeansDenoising(
                            image_uint8,
                            None,
                            h=float(nlm_h),
                            templateWindowSize=int(nlm_template_window_size),
                            searchWindowSize=int(nlm_search_window_size),
                        )
                        denoised = (
                            denoised_uint8.astype(np.float32) / 255.0
                        ) * (valid_max - valid_min) + valid_min
                    else:
                        denoised = np.full_like(work_data, valid_min, dtype=np.float32)
                else:
                    denoised = work_data
                if nodata is None:
                    denoised[nodata_mask] = np.nan
                else:
                    denoised[nodata_mask] = nodata
                profile.update(dtype="float32", count=1)
                with rasterio.open(denoise_output, "w", **profile) as dst:
                    dst.write(denoised.astype(np.float32), 1)
            result = 0
        elif method == "wavelet":
            try:
                import pywt
            except ImportError:
                raise ImportError(
                    "PyWavelets is required for method='wavelet'. Install with: pip install PyWavelets"
                )
            print(
                "  Wavelet denoising: "
                f"wavelet={wavelet_name}, level={wavelet_level}, threshold_mode={wavelet_threshold_mode}"
            )
            with rasterio.open(dem_input_path) as src:
                data = src.read(1).astype(np.float64)
                profile = src.profile.copy()
                nodata = src.nodata
                nodata_mask = np.isnan(data)
                if nodata is not None and not np.isnan(nodata):
                    nodata_mask = nodata_mask | (data == nodata)
                valid_data = data[~nodata_mask]
                fill_value = float(np.mean(valid_data)) if valid_data.size else 0.0
                work_data = data.copy()
                work_data[nodata_mask] = fill_value
                denoised = _denoise_wavelet(
                    work_data,
                    pywt_module=pywt,
                    wavelet_name=wavelet_name,
                    wavelet_level=wavelet_level,
                    threshold_mode=wavelet_threshold_mode,
                )
                if nodata is None:
                    denoised[nodata_mask] = np.nan
                else:
                    denoised[nodata_mask] = nodata
                profile.update(dtype="float32", count=1)
                with rasterio.open(denoise_output, "w", **profile) as dst:
                    dst.write(denoised.astype(np.float32), 1)
            result = 0
        elif method == "anisotropic_diffusion":
            print(
                "  Anisotropic diffusion: "
                f"iterations={pm_iterations}, kappa={pm_kappa}, gamma={pm_gamma}"
            )
            with rasterio.open(dem_input_path) as src:
                data = src.read(1).astype(np.float64)
                profile = src.profile.copy()
                nodata = src.nodata
                nodata_mask = np.isnan(data)
                if nodata is not None and not np.isnan(nodata):
                    nodata_mask = nodata_mask | (data == nodata)
                valid_data = data[~nodata_mask]
                fill_value = float(np.mean(valid_data)) if valid_data.size else 0.0
                work_data = data.copy()
                work_data[nodata_mask] = fill_value
                denoised = _anisotropic_diffusion(
                    work_data,
                    valid_mask=~nodata_mask,
                    iterations=pm_iterations,
                    kappa=pm_kappa,
                    gamma=pm_gamma,
                )
                if nodata is None:
                    denoised[nodata_mask] = np.nan
                else:
                    denoised[nodata_mask] = nodata
                profile.update(dtype="float32", count=1)
                with rasterio.open(denoise_output, "w", **profile) as dst:
                    dst.write(denoised.astype(np.float32), 1)
            result = 0
        elif method == "bilateral":
            try:
                from whitebox import WhiteboxTools
            except ImportError:
                raise ImportError(
                    "WhiteboxTools not installed. Install with: pip install whitebox"
                )
            wbt = WhiteboxTools()
            wbt.set_verbose_mode(True)
            wbt.set_compress_rasters(False)
            print(
                "  Bilateral filter: "
                f"sigma_dist={bilateral_sigma_dist}, sigma_int={bilateral_sigma_int}"
            )
            result = wbt.bilateral_filter(
                i=dem_input_path,
                output=denoise_output,
                sigma_dist=bilateral_sigma_dist,
                sigma_int=bilateral_sigma_int,
            )
        elif method == "gaussian":
            try:
                from whitebox import WhiteboxTools
            except ImportError:
                raise ImportError(
                    "WhiteboxTools not installed. Install with: pip install whitebox"
                )
            wbt = WhiteboxTools()
            wbt.set_verbose_mode(True)
            wbt.set_compress_rasters(False)
            print(f"  Gaussian filter: sigma={gaussian_sigma}")
            result = wbt.gaussian_filter(
                i=dem_input_path,
                output=denoise_output,
                sigma=gaussian_sigma,
            )
        else:
            raise ValueError(
                f"Unknown denoise_dem_wbt method: '{method}'. "
                "Valid options: 'feature_preserving', 'adaptive', 'total_variation', 'non_local_means', 'wavelet', 'anisotropic_diffusion', 'bilateral', 'gaussian'"
            )

        # Check if operation was successful
        if result != 0:
            raise RuntimeError(
                f"WhiteboxTools denoising method '{method}' failed with return code: {result}"
            )

        if not os.path.exists(denoise_output):
            raise FileNotFoundError(f"Output file was not created: {denoise_output}")

        print("[SUCCESS] Denoised DEM created")

        # Step 4: Reproject back to original CRS if needed
        if is_geographic and temp_utm_output:
            print(f"  -> Reprojecting back to original CRS: {original_crs}")

            with rasterio.open(temp_utm_output) as src_utm:
                # Calculate transform for original CRS
                from rasterio.warp import reproject, Resampling

                # Use original file dimensions to match input exactly
                with rasterio.open(dem_path) as src_orig:
                    orig_width = src_orig.width
                    orig_height = src_orig.height
                    orig_transform = src_orig.transform

                # Use original dimensions instead of recalculating
                # This ensures output matches input dimensions exactly
                profile = src_utm.profile.copy()
                profile.update(
                    {
                        'crs': original_crs,
                        'transform': orig_transform,  # Use original transform
                        'width': orig_width,  # Use original width
                        'height': orig_height,  # Use original height
                        'compress': 'deflate',
                        'tiled': False,
                    }
                )

                with rasterio.open(output_path, 'w', **profile) as dst:
                    reproject(
                        source=rasterio.band(src_utm, 1),
                        destination=rasterio.band(dst, 1),
                        src_transform=src_utm.transform,
                        src_crs=src_utm.crs,
                        dst_transform=orig_transform,  # Use original transform
                        dst_crs=original_crs,
                        resampling=Resampling.bilinear,
                    )

            print("  [OK] Reprojected back to original CRS (matched original dimensions)")

        # Copy original_bounds tags to output file to maintain cropping behavior
        if original_tags:
            with rasterio.open(output_path, 'r+') as dst:
                dst.update_tags(**original_tags)
            print("  Copied original_bounds tags to output")

        print(f"[SUCCESS] Final denoised DEM saved to: {output_path}")

        return output_path

    finally:
        # Clean up temporary files
        temp_files = [temp_input, temp_utm_input, temp_utm_output]
        for temp_file in temp_files:
            if temp_file and os.path.exists(temp_file):
                try:
                    os.remove(temp_file)
                    print(f"  Cleaned up temporary file: {temp_file}")
                except Exception as e:
                    print(f"  Warning: Could not remove temporary file {temp_file}: {e}")


def denoise_dem_bilateral(dem_path, output_path=None, sigma_dist=0.75, sigma_int=1.0):
    """
    Denoise DEM using WhiteboxTools bilateral filter (edge-preserving smoothing).

    Bilateral filter smooths the image while preserving edges by considering both
    spatial distance and intensity (elevation) difference between pixels.

    Args:
        dem_path: Path to input DEM GeoTIFF file
        output_path: Path for output denoised DEM (if None, creates temp file in same dir)
        sigma_dist: Standard deviation for spatial distance (default=0.75)
        sigma_int: Standard deviation for intensity/elevation difference (default=1.0)

    Returns:
        Path to denoised DEM file

    Example:
        >>> denoised_path = denoise_dem_bilateral('srtm.tif', 'srtm_bilateral.tif')
        >>> # Use denoised DEM for terrain calculations
        >>> terrain = calculate_terrain_attributes(denoised_path, ['slope', 'curvature'])
    """
    try:
        from whitebox import WhiteboxTools
    except ImportError:
        raise ImportError(
            "WhiteboxTools not installed. Install with: pip install whitebox"
        )

    # Create output path if not provided
    if output_path is None:
        base_dir = os.path.dirname(dem_path)
        base_name = os.path.splitext(os.path.basename(dem_path))[0]
        output_path = os.path.join(base_dir, f"{base_name}_bilateral.tif")

    # WhiteboxTools requires uncompressed or LZW/DEFLATE/PACKBITS compression
    # Always re-encode to ensure compatibility
    temp_input = None
    original_tags = {}
    try:
        with rasterio.open(dem_path) as src:
            print(f"  Input DEM compression: {src.profile.get('compress', 'none')}")
            print("  Re-encoding to uncompressed for WhiteboxTools compatibility...")

            # Preserve original_bounds tags to maintain cropping behavior
            tags = src.tags()
            for key in ['original_lon1', 'original_lat1', 'original_lon2', 'original_lat2']:
                if key in tags:
                    original_tags[key] = tags[key]
            if original_tags:
                print(f"  Preserving original_bounds tags: {original_tags}")

            # Create temporary file with uncompressed format
            temp_dir = os.path.dirname(output_path) if output_path else os.path.dirname(dem_path)
            os.makedirs(temp_dir, exist_ok=True)

            temp_base = os.path.splitext(os.path.basename(dem_path))[0]
            temp_input = os.path.join(temp_dir, f"{temp_base}_wbt_temp.tif")

            # Read data and metadata
            data = src.read()
            profile = src.profile.copy()

            # Set to uncompressed (most compatible)
            profile.update(compress=None, tiled=False)

            # Write uncompressed version
            with rasterio.open(temp_input, 'w', **profile) as dst:
                dst.write(data)

            dem_input_path = temp_input
            print(f"  Temporary uncompressed DEM: {temp_input}")

        # Initialize WhiteboxTools
        wbt = WhiteboxTools()
        wbt.set_verbose_mode(True)

        print("Denoising DEM with Bilateral Filter...")
        print(f"  Input: {dem_input_path}")
        print(f"  Output: {output_path}")
        print(f"  Sigma distance: {sigma_dist}, Sigma intensity: {sigma_int}")

        # Run bilateral filter
        result = wbt.bilateral_filter(
            i=dem_input_path,
            output=output_path,
            sigma_dist=sigma_dist,
            sigma_int=sigma_int,
        )

        # Check if operation was successful
        if result != 0:
            raise RuntimeError(f"WhiteboxTools bilateral_filter failed with return code: {result}")

        if not os.path.exists(output_path):
            raise FileNotFoundError(f"Output file was not created: {output_path}")

        # Copy original_bounds tags to output file to maintain cropping behavior
        if original_tags:
            with rasterio.open(output_path, 'r+') as dst:
                dst.update_tags(**original_tags)
            print("  Copied original_bounds tags to output")

        print(f"[SUCCESS] Denoised DEM saved to: {output_path}")

        return output_path

    finally:
        # Clean up temporary file if it was created
        if temp_input and os.path.exists(temp_input):
            try:
                os.remove(temp_input)
                print(f"  Cleaned up temporary file: {temp_input}")
            except Exception as e:
                print(f"  Warning: Could not remove temporary file {temp_input}: {e}")


def denoise_dem_gaussian(dem_path, output_path=None, sigma=0.75):
    """
    Denoise DEM using WhiteboxTools Gaussian filter (simple smoothing).

    Gaussian filter applies a weighted average using a Gaussian kernel.
    Fast and simple, but does not preserve edges as well as other filters.

    Args:
        dem_path: Path to input DEM GeoTIFF file
        output_path: Path for output denoised DEM (if None, creates temp file in same dir)
        sigma: Standard deviation of Gaussian kernel (default=0.75)

    Returns:
        Path to denoised DEM file

    Example:
        >>> denoised_path = denoise_dem_gaussian('srtm.tif', 'srtm_gaussian.tif')
        >>> # Use denoised DEM for terrain calculations
        >>> terrain = calculate_terrain_attributes(denoised_path, ['slope', 'curvature'])
    """
    try:
        from whitebox import WhiteboxTools
    except ImportError:
        raise ImportError(
            "WhiteboxTools not installed. Install with: pip install whitebox"
        )

    # Create output path if not provided
    if output_path is None:
        base_dir = os.path.dirname(dem_path)
        base_name = os.path.splitext(os.path.basename(dem_path))[0]
        output_path = os.path.join(base_dir, f"{base_name}_gaussian.tif")

    # WhiteboxTools requires uncompressed or LZW/DEFLATE/PACKBITS compression
    # Always re-encode to ensure compatibility
    temp_input = None
    original_tags = {}
    try:
        with rasterio.open(dem_path) as src:
            print(f"  Input DEM compression: {src.profile.get('compress', 'none')}")
            print("  Re-encoding to uncompressed for WhiteboxTools compatibility...")

            # Preserve original_bounds tags to maintain cropping behavior
            tags = src.tags()
            for key in ['original_lon1', 'original_lat1', 'original_lon2', 'original_lat2']:
                if key in tags:
                    original_tags[key] = tags[key]
            if original_tags:
                print(f"  Preserving original_bounds tags: {original_tags}")

            # Create temporary file with uncompressed format
            temp_dir = os.path.dirname(output_path) if output_path else os.path.dirname(dem_path)
            os.makedirs(temp_dir, exist_ok=True)

            temp_base = os.path.splitext(os.path.basename(dem_path))[0]
            temp_input = os.path.join(temp_dir, f"{temp_base}_wbt_temp.tif")

            # Read data and metadata
            data = src.read()
            profile = src.profile.copy()

            # Set to uncompressed (most compatible)
            profile.update(compress=None, tiled=False)

            # Write uncompressed version
            with rasterio.open(temp_input, 'w', **profile) as dst:
                dst.write(data)

            dem_input_path = temp_input
            print(f"  Temporary uncompressed DEM: {temp_input}")

        # Initialize WhiteboxTools
        wbt = WhiteboxTools()
        wbt.set_verbose_mode(True)

        print("Denoising DEM with Gaussian Filter...")
        print(f"  Input: {dem_input_path}")
        print(f"  Output: {output_path}")
        print(f"  Sigma: {sigma}")

        # Run gaussian filter
        result = wbt.gaussian_filter(
            i=dem_input_path,
            output=output_path,
            sigma=sigma,
        )

        # Check if operation was successful
        if result != 0:
            raise RuntimeError(f"WhiteboxTools gaussian_filter failed with return code: {result}")

        if not os.path.exists(output_path):
            raise FileNotFoundError(f"Output file was not created: {output_path}")

        # Copy original_bounds tags to output file to maintain cropping behavior
        if original_tags:
            with rasterio.open(output_path, 'r+') as dst:
                dst.update_tags(**original_tags)
            print("  Copied original_bounds tags to output")

        print(f"[SUCCESS] Denoised DEM saved to: {output_path}")

        return output_path

    finally:
        # Clean up temporary file if it was created
        if temp_input and os.path.exists(temp_input):
            try:
                os.remove(temp_input)
                print(f"  Cleaned up temporary file: {temp_input}")
            except Exception as e:
                print(f"  Warning: Could not remove temporary file {temp_input}: {e}")


def denoise_dem(dem_path, output_path=None, method='feature_preserving', **kwargs):
    """
    Universal DEM denoising function supporting multiple filtering methods.

    Args:
        dem_path: Path to input DEM GeoTIFF file
        output_path: Path for output denoised DEM (if None, auto-generated)
        method: Denoising method to use. Options:
            - 'feature_preserving': Feature-preserving smoothing (default)
                  Preserves terrain features like ridges and valleys
                  Parameters: filter_size=11, norm_diff=15.0, num_iter=3
            - 'bilateral': Bilateral filter (edge-preserving)
                  Preserves sharp boundaries while smoothing
                  Parameters: sigma_dist=0.75, sigma_int=1.0, num_iter=1
            - 'gaussian': Gaussian filter (simple smoothing)
                  Fast, simple smoothing without edge preservation
                  Parameters: sigma=0.75
        **kwargs: Method-specific parameters (see individual functions)

    Returns:
        Path to denoised DEM file

    Examples:
        >>> # Feature-preserving smoothing (default)
        >>> denoised = denoise_dem('srtm.tif')

        >>> # Bilateral filter with custom parameters
        >>> denoised = denoise_dem('srtm.tif', method='bilateral', sigma_dist=1.0)

        >>> # Gaussian filter
        >>> denoised = denoise_dem('srtm.tif', method='gaussian', sigma=1.0)
    """
    if method == 'feature_preserving':
        return denoise_dem_wbt(dem_path, output_path, **kwargs)
    if method == 'bilateral':
        return denoise_dem_bilateral(dem_path, output_path, **kwargs)
    if method == 'gaussian':
        return denoise_dem_gaussian(dem_path, output_path, **kwargs)
    raise ValueError(
        f"Unknown denoising method: '{method}'. "
        "Valid options: 'feature_preserving', 'bilateral', 'gaussian'"
    )
