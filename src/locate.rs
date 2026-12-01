use anyhow::{Context, Result, bail};
use serde::{Deserialize, Serialize};
use std::process::Command;

#[derive(Debug, Clone, Serialize)]
pub struct GeoLocation {
    pub latitude: f64,
    pub longitude: f64,
    pub city: Option<String>,
    pub country: Option<String>,
    pub source: String,
}

#[derive(Deserialize)]
struct IpWhoIsResp {
    success: Option<bool>,
    latitude: Option<f64>,
    longitude: Option<f64>,
    city: Option<String>,
    country: Option<String>,
}

#[derive(Deserialize)]
struct IpApiResp {
    status: Option<String>,
    lat: Option<f64>,
    lon: Option<f64>,
    city: Option<String>,
    country: Option<String>,
}

pub fn fetch_ip_location() -> Result<GeoLocation> {
    if let Ok(loc) = query_ipwhois() {
        return Ok(loc);
    }
    query_ip_api()
        .context("failed to determine location via IP geolocation (check network connection)")
}

fn query_ipwhois() -> Result<GeoLocation> {
    let body = curl_get("https://ipwho.is/")?;
    let resp: IpWhoIsResp = serde_json::from_str(&body)?;
    if resp.success == Some(false) {
        bail!("ipwho.is returned success=false");
    }
    let latitude = resp
        .latitude
        .context("missing latitude in ipwho.is response")?;
    let longitude = resp
        .longitude
        .context("missing longitude in ipwho.is response")?;
    Ok(GeoLocation {
        latitude,
        longitude,
        city: resp.city,
        country: resp.country,
        source: "ipwho.is".to_string(),
    })
}

fn query_ip_api() -> Result<GeoLocation> {
    let body = curl_get("http://ip-api.com/json/?fields=status,country,city,lat,lon")?;
    let resp: IpApiResp = serde_json::from_str(&body)?;
    if resp.status.as_deref() != Some("success") {
        bail!("ip-api.com returned non-success status");
    }
    let latitude = resp.lat.context("missing lat in ip-api.com response")?;
    let longitude = resp.lon.context("missing lon in ip-api.com response")?;
    Ok(GeoLocation {
        latitude,
        longitude,
        city: resp.city,
        country: resp.country,
        source: "ip-api.com".to_string(),
    })
}

fn curl_get(url: &str) -> Result<String> {
    let output = Command::new("curl")
        .args(["-fsSL", "--max-time", "8", url])
        .output()
        .context("failed to run curl")?;
    if !output.status.success() {
        bail!(
            "curl {} failed: {}",
            url,
            String::from_utf8_lossy(&output.stderr).trim()
        );
    }
    String::from_utf8(output.stdout).context("non-UTF-8 response from geolocation API")
}
