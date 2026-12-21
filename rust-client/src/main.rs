mod api;

use anyhow::{Context, Result};
use api::{Coin, Api};
use clap::{Parser, Subcommand};
use std::collections::HashMap;
use std::time::Duration;

#[derive(Parser, Debug)]
#[command(version, about = "kazcoins.nationalbank.kz public-endpoint client")]
struct Cli {
    #[arg(env = "KC_TELEGRAM_TOKEN", long)]
    telegram_token: Option<String>,
    #[arg(env = "KC_TELEGRAM_CHAT", long)]
    telegram_chat: Option<String>,
    #[command(subcommand)]
    cmd: Cmd,
}

#[derive(Subcommand, Debug)]
enum Cmd {
    /// Show working hours / status
    Hours,
    /// List active coins from the catalogue
    List {
        #[arg(long, default_value_t = 200)]
        size: u32,
    },
    /// Show a coin card
    Coin { id: i64 },
    /// Show quantity for a coin
    Qty { id: i64 },
    /// Poll for a coin matching `name` (case-insensitive substring) and notify when on sale
    Monitor {
        #[arg(long)]
        name: Option<String>,
        #[arg(long)]
        id: Option<i64>,
        #[arg(long, default_value_t = 1000)]
        interval_ms: u64,
        #[arg(long, default_value_t = 0)]
        max_rounds: u64,
    },
}

#[tokio::main]
async fn main() -> Result<()> {
    let cli = Cli::parse();
    let api = Api::new()?;

    match cli.cmd {
        Cmd::Hours => {
            let wh = api.working_hours().await?;
            println!(
                "status={} window={}–{}",
                wh.status, wh.start_time, wh.close_time
            );
        }
        Cmd::List { size } => {
            let cat = api.catalogue(1, size).await?;
            println!(
                "coins in catalogue: {} (page {} / {})",
                cat.pagination.total, cat.pagination.page, cat.pagination.size
            );
            for c in cat.content {
                println!(
                    "  #{:<5} {:<45} price={:<8} qty={:<3} active={}",
                    c.id,
                    c.name,
                    c.price.unwrap_or(0),
                    c.quantity.unwrap_or(0),
                    c.is_active,
                );
            }
        }
        Cmd::Coin { id } => {
            let c = api.coin(id).await?;
            println!("{}", serde_json::to_string_pretty(&c)?);
        }
        Cmd::Qty { id } => {
            let q = api.quantity(id).await?;
            println!("{}", serde_json::to_string_pretty(&q)?);
        }
        Cmd::Monitor {
            name,
            id,
            interval_ms,
            max_rounds,
        } => {
            let token = cli.telegram_token.clone();
            let chat = cli.telegram_chat.clone();
            if token.is_none() || chat.is_none() {
                println!("[monitor] telegram not configured — notifications go to stdout");
            }
            monitor(&api, name, id, interval_ms, max_rounds, token, chat).await?;
        }
    }
    Ok(())
}

async fn monitor(
    api: &Api,
    name: Option<String>,
    id: Option<i64>,
    interval_ms: u64,
    max_rounds: u64,
    token: Option<String>,
    chat: Option<String>,
) -> Result<()> {
    let needle = name.map(|n| n.to_lowercase());
    let mut prev: HashMap<i64, i64> = HashMap::new();
    let mut round: u64 = 0;

    loop {
        round += 1;
        if max_rounds > 0 && round > max_rounds {
            break;
        }

        match api.catalogue_all().await {
            Ok(coins) => {
                let wh = api.working_hours().await.ok();
                let shop_open = wh.as_ref().map(|w| w.status).unwrap_or(false);

                let hits: Vec<&Coin> = coins
                    .iter()
                    .filter(|c| {
                        if let Some(want_id) = id {
                            return c.id == want_id;
                        }
                        match &needle {
                            Some(n) => c.name.to_lowercase().contains(n),
                            None => true,
                        }
                    })
                    .collect();

                for c in hits {
                    let new_qty = c.quantity.unwrap_or(0);
                    let old_qty = prev.get(&c.id).copied();
                    if new_qty > 0 && old_qty.unwrap_or(0) == 0 {
                        let msg = format!(
                            "[kazcoins] {name} (#{id}) is in stock: qty={new_qty}, price={price}, active={active}, shop_open={shop_open}. "
                            , name = c.name, id = c.id, price = c.price.unwrap_or(0), active = c.is_active
                        );
                        println!("{msg}");
                        notify(token.as_deref(), chat.as_deref(), &msg).await;
                    }
                    prev.insert(c.id, new_qty);
                }

                if let Some(needle) = &needle {
                    let known = prev.iter().any(|(cid, _)| {
                        coins
                            .iter()
                            .any(|c| c.id == *cid && c.name.to_lowercase().contains(needle))
                    });
                    if !known {
                        println!("[monitor] no match yet for '{needle}' (round {round})");
                    }
                }
            }
            Err(e) => eprintln!("[monitor] fetch error: {e:#}"),
        }

        tokio::time::sleep(Duration::from_millis(interval_ms)).await;
    }
    Ok(())
}

async fn notify(token: Option<&str>, chat: Option<&str>, msg: &str) {
    let (Some(tok), Some(chat)) = (token, chat) else {
        return;
    };
    let url = format!("https://api.telegram.org/bot{tok}/sendMessage");
    let body = serde_json::json!({
        "chat_id": chat,
        "text": msg,
        "disable_web_page_preview": true,
    });
    if let Ok(client) = reqwest::Client::builder()
        .timeout(Duration::from_secs(10))
        .build()
    {
        let _ = client.post(url).json(&body).send().await;
    }
}
