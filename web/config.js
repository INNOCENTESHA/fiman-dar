// Public URL of the cloud bucket that the Sentinel-1 workflow writes to, for example
// "https://storage.googleapis.com/my-fiman-bucket". Leave empty until the bucket exists:
// the map then shows only the rainfall forecast.
window.FIMAN_CONFIG = {
  dataBaseUrl: "",
  aoi: "dar_es_salaam",
  center: [39.12, -6.82],
  zoom: 10,
};
