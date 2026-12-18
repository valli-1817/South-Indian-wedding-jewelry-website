# Sri Anandha Jewelers – Virtual South Indian Bridal Jewelry Exhibition & Online Store

A full-stack e-commerce web application built with **Python Flask**, **Boto3**, **Amazon DynamoDB**, **Amazon SNS**, **AWS IAM**, and **Amazon EC2** deployment support, celebrating traditional South Indian bridal jewelry.

---

## 1. Project Introduction & Problem Statement

Traditional South Indian bridal jewelry (Temple Jewelry, Kasu Mala, Nakshi Haram, Mango Mala, Vanki, Oddiyanam) is deeply rooted in heritage, yet many regional artisans and heritage jewelers lack an authentic, scalable online exhibition platform. **Sri Anandha Jewelers** bridges this gap by offering a luxury virtual showroom with secure user accounts, wishlist & cart management, an interactive cultural quiz that rewards a 10% bridal discount coupon, and automated order notifications via Amazon SNS.

---

## 2. Project Objectives & Features

- **Secure Authentication:** Registration and login with Werkzeug password hashing and HTTP-only Flask sessions.
- **Bridal Catalog:** 12 traditional categories with search, category filtering, price sorting, and detailed product views.
- **Private Wishlist & Cart:** Per-user DynamoDB persistence, duplicate prevention, and server-side price calculation.
- **Traditional Jewelry Quiz:** 10-question interactive quiz evaluated on the server; scoring 7+/10 awards a unique `ANANDHA10XXXX` 10% discount coupon.
- **Customer Dashboard & Checkout:** View coupons, order history, and place Cash on Delivery (COD) orders with conditional DynamoDB coupon redemption.
- **Amazon SNS Notifications:** Automatic order confirmation alerts published to an SNS topic.

---

## 3. Technology Stack

- **Frontend:** HTML5, CSS3, JavaScript, Bootstrap 5 (CDN), Bootstrap Icons (CDN)
- **Backend:** Python 3, Flask, Boto3, Werkzeug, python-dotenv, Gunicorn
- **Cloud & Database:** Amazon DynamoDB, Amazon SNS, AWS IAM, Amazon EC2 (Ubuntu + Nginx + systemd)

---

## 4. System Architecture

```mermaid
flowchart LR
    User["Customer Browser"] -->|HTTPS| Nginx["Nginx Reverse Proxy"]
    Nginx -->|Proxy Pass| Gunicorn["Gunicorn + Flask (app.py)"]
    Gunicorn -->|Boto3 + IAM Role| DDB["Amazon DynamoDB (6 Tables)"]
    Gunicorn -->|Boto3 + IAM Role| SNS["Amazon SNS Topic"]
    SNS -->|Email / SMS| Admin["Store Admin / Subscriber"]
```

---

## 5. Folder Structure

```text
sri_anandha_jewelers/
├── app.py
├── requirements.txt
├── README.md
├── .env.example
├── .gitignore
└── templates/
    ├── base.html
    ├── index.html
    ├── register.html
    ├── login.html
    ├── products.html
    ├── product_details.html
    ├── wishlist.html
    ├── cart.html
    ├── quiz.html
    ├── dashboard.html
    ├── checkout.html
    ├── order_success.html
    ├── orders.html
    ├── about.html
    ├── contact.html
    └── 404.html
```

---

## 6. Amazon DynamoDB Database Design

```mermaid
erDiagram
    AnandhaUsers ||--o{ AnandhaWishlists : "has"
    AnandhaUsers ||--o{ AnandhaCarts : "has"
    AnandhaUsers ||--o{ AnandhaCoupons : "earns"
    AnandhaUsers ||--o{ AnandhaOrders : "places"
    AnandhaProducts ||--o{ AnandhaWishlists : "saved_in"
    AnandhaProducts ||--o{ AnandhaCarts : "added_to"
```

### Tables & Keys (Create in `ap-south-1` or your chosen `AWS_REGION`)

| Table Name | Partition Key | Sort Key | Global Secondary Index (GSI) |
| :--- | :--- | :--- | :--- |
| `AnandhaUsers` | `user_id` (String) | — | `EmailIndex` on `email` (String) |
| `AnandhaProducts` | `product_id` (String) | — | — |
| `AnandhaWishlists` | `user_id` (String) | `product_id` (String) | — |
| `AnandhaCarts` | `user_id` (String) | `product_id` (String) | — |
| `AnandhaCoupons` | `coupon_code` (String) | — | — |
| `AnandhaOrders` | `order_id` (String) | — | `UserOrdersIndex` on `user_id` (String) |

---

## 7. AWS IAM Security (Least-Privilege Policy)

Attach an IAM Role to your EC2 instance with the following least-privilege policy (replace `<ACCOUNT_ID>` and `<REGION>`):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "dynamodb:GetItem",
        "dynamodb:PutItem",
        "dynamodb:UpdateItem",
        "dynamodb:DeleteItem",
        "dynamodb:Query",
        "dynamodb:Scan"
      ],
      "Resource": [
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/AnandhaUsers",
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/AnandhaUsers/index/*",
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/AnandhaProducts",
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/AnandhaWishlists",
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/AnandhaCarts",
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/AnandhaCoupons",
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/AnandhaOrders",
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/AnandhaOrders/index/*"
      ]
    },
    {
      "Effect": "Allow",
      "Action": ["sns:Publish"],
      "Resource": "arn:aws:sns:<REGION>:<ACCOUNT_ID>:AnandhaOrderNotifications"
    }
  ]
}
```

---

## 8. Amazon SNS Setup

1. Open **Amazon SNS** in AWS Console → **Topics** → **Create topic** (Standard) named `AnandhaOrderNotifications`.
2. Copy the Topic ARN and set `SNS_TOPIC_ARN` in `.env` (or systemd environment).
3. Click **Create subscription**, choose **Email**, enter your email address, and confirm the subscription from your inbox.

---

## 9. Local Installation & Running

```bash
python -m venv venv
# Windows: venv\Scripts\activate | Linux/Mac: source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your AWS_REGION, SNS_TOPIC_ARN, and SECRET_KEY
python app.py --seed
python app.py
```

Visit `http://127.0.0.1:5000`.

---

## 10. Amazon EC2 Deployment (Ubuntu)

1. **Launch EC2:** Ubuntu 24.04 LTS, attach the IAM Role created above, and open ports `22` (SSH), `80` (HTTP), and `443` (HTTPS) in the Security Group.
2. **Install dependencies:**
   ```bash
   sudo apt update && sudo apt install -y python3-pip python3-venv nginx
   git clone <your-repo-url> /home/ubuntu/sri_anandha_jewelers
   cd /home/ubuntu/sri_anandha_jewelers
   python3 -m venv venv && source venv/bin/activate
   pip install -r requirements.txt
   ```
3. **Configure systemd (`/etc/systemd/system/anandha.service`):**
   ```ini
   [Unit]
   Description=Sri Anandha Jewelers Flask App
   After=network.target

   [Service]
   User=ubuntu
   WorkingDirectory=/home/ubuntu/sri_anandha_jewelers
   Environment="AWS_REGION=ap-south-1"
   Environment="SECRET_KEY=your-production-secret-key"
   Environment="FLASK_ENV=production"
   Environment="SNS_TOPIC_ARN=arn:aws:sns:ap-south-1:123456789012:AnandhaOrderNotifications"
   ExecStart=/home/ubuntu/sri_anandha_jewelers/venv/bin/gunicorn --workers 3 --bind 127.0.0.1:5000 app:app
   Restart=always

   [Install]
   WantedBy=multi-user.target
   ```
   Enable and start: `sudo systemctl enable --now anandha`.
4. **Configure Nginx (`/etc/nginx/sites-available/anandha`):**
   ```nginx
   server {
       listen 80;
       server_name yourdomain.com;
       location / {
           proxy_pass http://127.0.0.1:5000;
           proxy_set_header Host $host;
           proxy_set_header X-Real-IP $remote_addr;
       }
   }
   ```
   Enable site: `sudo ln -s /etc/nginx/sites-available/anandha /etc/nginx/sites-enabled/ && sudo nginx -t && sudo systemctl restart nginx`.
5. **HTTPS with Certbot:** `sudo apt install -y certbot python3-certbot-nginx && sudo certbot --nginx -d yourdomain.com`.

---

## 11. Application Routes & Testing Checklist

| Route | Method | Description |
| :--- | :--- | :--- |
| `/` | GET | Home page with featured categories & products |
| `/products` | GET | Search, filter, and sort jewelry |
| `/product/<id>` | GET | Product details & related items |
| `/register`, `/login`, `/logout` | GET, POST | User authentication |
| `/wishlist` | GET | View private wishlist |
| `/cart` | GET | View & update shopping cart |
| `/quiz`, `/quiz/submit` | GET, POST | 10-question quiz & 10% coupon reward |
| `/dashboard` | GET | Profile, coupons, and recent orders |
| `/checkout`, `/order-success/<id>`, `/orders` | GET, POST | Checkout, COD order, SNS alert, order history |
