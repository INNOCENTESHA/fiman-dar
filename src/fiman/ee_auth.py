"""Authenticate to Earth Engine with a service account taken from the environment.

In GitHub Actions the key JSON lives in the EE_SERVICE_ACCOUNT_KEY secret, so no
key file is ever stored on anyone's computer or in the repository.
"""

from __future__ import annotations

import json
import os


def initialize():
    import ee

    project = os.environ.get("GOOGLE_CLOUD_PROJECT")
    key = os.environ.get("EE_SERVICE_ACCOUNT_KEY")
    if key:
        info = json.loads(key)
        credentials = ee.ServiceAccountCredentials(info["client_email"], key_data=key)
        ee.Initialize(credentials, project=project or info.get("project_id"))
    else:
        # Falls back to cloud-provided credentials (e.g. Cloud Run / Colab).
        ee.Initialize(project=project)
    return ee
