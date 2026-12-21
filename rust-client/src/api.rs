use anyhow::{Context, Result};
use reqwest::Client;
use serde::{Deserialize, Serialize};
use std::time::Duration;

pub const BASE: &str = "https://api-kazcoins.nationalbank.kz";

#[derive(Debug, Deserialize, Serialize, Clone)]
pub struct SeriesRef {
    pub id: i64,
    pub name_: Option<String>,
}

#[derive(Debug, Deserialize, Serialize, Clone)]
pub struct Coin {
    pub id: i64,
    pub name: String,
    #[serde(default)]
    pub series: Option<SeriesRef>,
    #[serde(default)]
    pub is_active: i64,
    #[serde(default)]
    pub is_sale_mobile_app_only: i64,
    #[serde(default)]
    pub price: Option<i64>,
    #[serde(default)]
    pub prod_date: Option<String>,
    #[serde(default)]
    pub circulation: Option<i64>,
    #[serde(default)]
    pub quantity: Option<i64>,
}

#[derive(Debug, Deserialize)]
pub struct Catalogue {
    pub content: Vec<Coin>,
    pub pagination: Pagination,
}

#[derive(Debug, Deserialize)]
pub struct Pagination {
    #[serde(rename = "totalElements")]
    pub total: i64,
    pub page: i64,
    pub size: i64,
}

#[derive(Debug, Deserialize)]
pub struct WorkHours {
    pub status: bool,
    pub start_time: String,
    pub close_time: String,
}

#[derive(Debug, Deserialize)]
#[serde(tag = "kind")]
pub enum ApiError {
    ShopClosed,
    Http { code: u16, body: String },
}

pub struct Api {
    client: Client,
}

impl Api {
    pub fn new() -> Result<Self> {
        let client = Client::builder()
            .user_agent("kazcoins-client/0.1 (public-endpoints-only)")
            .timeout(Duration::from_secs(10))
            .build()?;
        Ok(Self { client })
    }

    pub async fn catalogue(&self, page: u32, size: u32) -> Result<Catalogue> {
        let url = format!("{BASE}/api/catalogue?page={page}&size={size}");
        let resp = self.client.get(&url).send().await?.error_for_status()?;
        Ok(resp.json::<Catalogue>().await?)
    }

    pub async fn catalogue_all(&self) -> Result<Vec<Coin>> {
        let mut all = Vec::new();
        let first = self.catalogue(1, 200).await?;
        all.extend(first.content);
        let total_pages = (first.pagination.total as f64 / first.pagination.size as f64).ceil() as i64;
        for p in 2..=total_pages.max(1) {
            all.extend(self.catalogue(p as u32, 200).await?.content);
        }
        Ok(all)
    }

    pub async fn coin(&self, id: i64) -> Result<serde_json::Value> {
        let url = format!("{BASE}/api/coin/{id}");
        let resp = self.client.get(&url).send().await?.error_for_status()?;
        let v: serde_json::Value = resp.json().await?;
        match v.get("data") {
            Some(d) => Ok(d.clone()),
            None => Result::Err(anyhow::anyhow!("unexpected response: {v}")),
        }
    }

    pub async fn quantity(&self, id: i64) -> Result<serde_json::Value> {
        let url = format!("{BASE}/api/coin/{id}/quantity");
        let resp = self.client.get(&url).send().await?.error_for_status()?;
        Ok(resp.json().await?)
    }

    pub async fn working_hours(&self) -> Result<WorkHours> {
        let url = format!("{BASE}/api/working-hours");
        let resp = self.client.get(&url).send().await?.error_for_status()?;
        #[derive(Deserialize)]
        struct Envelope {
            message: String,
            data: WorkHours,
        }
        let env = resp.json::<Envelope>().await.context("working-hours parse")?;
        if env.message != "Success" {
            anyhow::bail!("unexpected message: {}", env.message);
        }
        Ok(env.data)
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn catalogue_pagination_math() {
        let total: i64 = 45;
        let size: i64 = 20;
        let pages = (total as f64 / size as f64).ceil() as i64;
        assert_eq!(pages, 3);
    }
}
