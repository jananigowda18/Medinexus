# Medinexus
Medicine inventory for hospitals and medical stores.

Stack: HTML, CSS, JavaScript (frontend) · Python + Flask (backend) · MongoDB Atlas (database) · Excel export (openpyxl)

    app.py              Flask API and Excel export
    static/index.html   page
    static/style.css    styles
    static/app.js       frontend logic

## Set up MongoDB Atlas
1. Create a free cluster at https://cloud.mongodb.com.
2. Database Access: add a database user and password.
3. Network Access: add your IP address (0.0.0.0/0 only while testing).
4. Connect > Drivers: copy the connection string.

## Run
    python -m venv venv
    venv\Scripts\activate        (Windows)   or   source venv/bin/activate   (Mac/Linux)
    pip install -r requirements.txt
    copy .env.example .env       (Windows)   or   cp .env.example .env       (Mac/Linux)
    python app.py                # http://localhost:3000

Edit `.env` first: paste your connection string as MONGODB_URI and set JWT_SECRET to a long random string.

## Roles
- admin: everything, plus Team (approve or reject members, activity log). Extra admins can sign up with the ORGID but need an existing admin to approve them.
- inventory: catalogue, deliveries, request approval.
- staff: update stock, check availability, raise requests.

## Troubleshooting
SSL handshake failed / ServerSelectionTimeoutError: Atlas is blocking your IP. In Atlas open Security > Network Access and add your current IP (or 0.0.0.0/0 while testing), wait about a minute, and retry. Also check your user and password in the connection string; special characters in the password must be URL-encoded.
"db already exists with different case": set DB_NAME in .env to the exact name already in Atlas (for example MediNexus).

## Verification codes and expiry email alerts
Registration (organization and member) sends a 6-digit code to the email and another to the mobile number. Both must be entered before the account exists. Codes expire in 10 minutes, allow 5 wrong tries, and resending waits 60 seconds.
Without settings in .env the app is in development mode: codes and alert emails are printed in the server window. That is fine for testing but it is NOT real verification. Set SMTP_* for email and SMS_PROVIDER (twilio or fast2sms) for SMS.
Expiry alerts: the server checks every hour and emails the admin and inventory heads when a batch enters one of the alert windows (default 30, 10 and 5 days) and once more when it expires. Admins change the windows in Profile.
The number shared with another hospital after a request is accepted is the hospital contact number entered at organization registration. Personal mobile numbers are never shared outside the hospital.