# ElevenLabs Telegram Voice Bot

## Setup
1. Telegram pe @BotFather > /newbot > token copy karo.
2. ElevenLabs pe API key banao. Permissions: Text to Speech, Voices (read), User (read, /credits ke liye).
3. My Voices mein kam se kam ek voice rakho. Free plan: Voice Design se banao
   (Voice Library voices free plan pe API se nahi chalti).
4. `.env.example` ko `.env` naam se copy karke values bharo.
5. Run:

       pip install -r requirements.txt
       python bot.py

## Render deploy
- GitHub pe push karo (`.env` push mat karna).
- New > Web Service. Build: `pip install -r requirements.txt`, Start: `python bot.py`
- Environment mein `.env` wali values daalo. Webhook mode apne aap on hota hai.

## Dhyan rahe
- Free Render service idle hone pe so jaati hai, pehla reply late aa sakta hai.
- `bot.db` Render pe redeploy/restart pe reset hota hai. Permanent data ke liye persistent disk ya database lagao.
- Bot ke sab users aapke account ki voices use kar sakte hain. Personal clone ho to `VOICE_IDS` set karo.
