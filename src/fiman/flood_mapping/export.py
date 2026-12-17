"""Send results to cloud storage. Nothing is written to the local disk."""

from __future__ import annotations

import json
import os


def start_exports(ee, result, region, bucket: str, prefix: str, cfg: dict) -> list[str]:
    """Start Earth Engine export tasks that write straight to Google Cloud Storage."""
    exp = cfg["export"]
    tasks = []
    raster = ee.batch.Export.image.toCloudStorage(
        image=result.flood.unmask(0).toByte(),
        description=f"fiman_flood_raster_{prefix.replace('/', '_')}"[:100],
        bucket=bucket,
        fileNamePrefix=f"{prefix}/flood_extent",
        region=region,
        scale=exp["scale_m"],
        crs=exp["crs"],
        maxPixels=1e10,
        fileFormat="GeoTIFF",
        formatOptions={"cloudOptimized": True},
    )
    vectors = result.flood.reduceToVectors(
        geometry=region,
        scale=20,
        geometryType="polygon",
        eightConnected=True,
        labelProperty="flood",
        maxPixels=1e10,
        tileScale=4,
    )
    vector = ee.batch.Export.table.toCloudStorage(
        collection=vectors,
        description=f"fiman_flood_vector_{prefix.replace('/', '_')}"[:100],
        bucket=bucket,
        fileNamePrefix=f"{prefix}/flood_extent",
        fileFormat="GeoJSON",
    )
    for task in (raster, vector):
        task.start()
        tasks.append(task.id)
    return tasks


def upload_json(bucket: str, path: str, payload: dict) -> str:
    """Write a small JSON summary to Cloud Storage and return its gs:// URL."""
    from google.cloud import storage

    blob = storage.Client(project=os.environ.get("GOOGLE_CLOUD_PROJECT")).bucket(bucket).blob(path)
    blob.cache_control = "no-cache"
    blob.upload_from_string(json.dumps(payload, indent=2), content_type="application/json")
    return f"gs://{bucket}/{path}"
