SPORT Bot - Catroom API

Environment variables:
CATLINK_API_TOKEN = your Catroom bot token
WEBHOOK_SECRET = optional webhook secret
DATABASE_PATH = /var/data/sport.db (recommended with Render persistent disk)

Webhook URL:
https://YOUR-SERVICE.onrender.com/webhook

Health check:
https://YOUR-SERVICE.onrender.com/

Notes:
- Uses the same cr0.ir Bot API pattern proven by your working Catlink code.
- Native sendDice support must exist on the Catroom API for the five game dice to work.
- Game score mapping is provisional and must be checked against actual returned dice values.
- Profile totals and room state are stored in SQLite.
- Render persistent disk is required to preserve SQLite data across redeploys.
- The sample secret header matches the header in the working Catlink code.
