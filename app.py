import os
import sys
import uuid
import secrets
import logging
from datetime import datetime, timezone
from decimal import Decimal
from functools import wraps

import boto3
from boto3.dynamodb.conditions import Key, Attr
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError
from dotenv import load_dotenv
from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    jsonify,
    abort,
    send_from_directory,
)
from werkzeug.security import generate_password_hash, check_password_hash

# Load environment variables from .env for local development
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("sri_anandha_jewelers")

app = Flask(__name__)

# Security & Session Configuration
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("FLASK_ENV") == "production"

# AWS Configuration
AWS_REGION = os.environ.get("AWS_REGION", "ap-south-1")
SNS_TOPIC_ARN = os.environ.get("SNS_TOPIC_ARN", "").strip()

# DynamoDB Table Names (Exact schema names)
USERS_TABLE = "AnandhaUsers"
PRODUCTS_TABLE = "AnandhaProducts"
WISHLISTS_TABLE = "AnandhaWishlists"
CARTS_TABLE = "AnandhaCarts"
COUPONS_TABLE = "AnandhaCoupons"
ORDERS_TABLE = "AnandhaOrders"

# Global Secondary Index Names
USERS_EMAIL_GSI = "EmailIndex"
ORDERS_USER_GSI = "UserOrdersIndex"

# Jewelry Categories
CATEGORIES = [
    "Bridal Haram",
    "Bridal Sets",
    "Temple Jewelry",
    "Antique Jewelry",
    "Gold Necklaces",
    "Gold Bangles",
    "Jhumka Earrings",
    "Gold Rings",
    "Kundan Jewelry",
    "Maang Tikka",
    "Diamond Jewelry",
]

# ---------------------------------------------------------------------------
# AWS Boto3 Clients (Uses EC2 IAM Role or default credential provider chain)
# ---------------------------------------------------------------------------
dynamodb = boto3.resource("dynamodb", region_name=AWS_REGION)
sns_client = boto3.client("sns", region_name=AWS_REGION)


def get_table(table_name):
    """Return a DynamoDB Table resource."""
    return dynamodb.Table(table_name)


def handle_aws_error(err, context="AWS operation"):
    """Log AWS errors clearly and return a user-friendly message."""
    if isinstance(err, NoCredentialsError):
        logger.error("%s failed: AWS credentials not found.", context)
        return "AWS credentials are not configured. Please attach an IAM role or configure AWS credentials."
    if isinstance(err, ClientError):
        code = err.response.get("Error", {}).get("Code", "Unknown")
        msg = err.response.get("Error", {}).get("Message", str(err))
        logger.error("%s failed [%s]: %s", context, code, msg)
        if code == "ResourceNotFoundException":
            return "Database table not found. Please ensure all DynamoDB tables are created."
        return f"Database error ({code}). Please try again later."
    logger.error("%s failed: %s", context, str(err))
    return "An unexpected service error occurred. Please try again."


# ---------------------------------------------------------------------------
# CSRF Protection & Template Context
# ---------------------------------------------------------------------------
def generate_csrf_token():
    """Generate and store a per-session CSRF token."""
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_hex(32)
    return session["_csrf_token"]


@app.before_request
def csrf_protect():
    """Validate CSRF token on all state-changing POST requests."""
    if request.method == "POST":
        token = session.get("_csrf_token")
        submitted_token = request.form.get("csrf_token") or request.headers.get("X-CSRFToken")
        if not token or not submitted_token or not secrets.compare_digest(token, submitted_token):
            logger.warning("CSRF validation failed for %s", request.path)
            if request.is_json:
                return jsonify({"error": "Invalid or missing CSRF token."}), 403
            flash("Security validation failed. Please refresh the page and try again.", "danger")
            return redirect(request.referrer or url_for("index"))


@app.context_processor
def inject_globals():
    """Inject CSRF token, categories, and cart/wishlist counts into all templates."""
    cart_count = 0
    wishlist_count = 0
    if "user_id" in session:
        try:
            cart_items = get_user_cart_raw(session["user_id"])
            cart_count = sum(int(item.get("quantity", 1)) for item in cart_items)
            wishlist_items = get_user_wishlist_raw(session["user_id"])
            wishlist_count = len(wishlist_items)
        except Exception:
            pass
    return {
        "csrf_token": generate_csrf_token,
        "categories": CATEGORIES,
        "cart_count": cart_count,
        "wishlist_count": wishlist_count,
        "current_year": datetime.now().year,
    }


# ---------------------------------------------------------------------------
# Authentication Decorator
# ---------------------------------------------------------------------------
def login_required(f):
    """Protect routes that require an authenticated user."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in to access this page.", "warning")
            return redirect(url_for("login", next=request.path))
        return f(*args, **kwargs)
    return decorated_function


# ---------------------------------------------------------------------------
# Sample Jewelry Products (South Indian Bridal Collection)
# ---------------------------------------------------------------------------
SAMPLE_PRODUCTS = [
    {
        "product_id": "SAJ-1001",
        "name": "Royal Peacock Nakshi Bridal Haram",
        "category": "Bridal Haram",
        "description": "Majestic long South Indian bridal haram featuring Nakshi carvings and traditional temple motifs.",
        "price": Decimal("64000"),
        "image_url": "/images/bridal_haram/bridal_haram.png",
        "availability": "In Stock",
        "popularity": 98,
    },
    {
        "product_id": "SAJ-1002",
        "name": "Kanchipuram Complete Bridal Set",
        "category": "Bridal Sets",
        "description": "Coordinated South Indian bridal jewelry set including choker, long haram, and matching ornaments.",
        "price": Decimal("89000"),
        "image_url": "/images/bridal_sets/bridal_sets.png",
        "availability": "In Stock",
        "popularity": 99,
    },
    {
        "product_id": "SAJ-1003",
        "name": "Sacred Lakshmi Temple Necklace",
        "category": "Temple Jewelry",
        "description": "Handcrafted 22K gold-finish temple jewelry featuring Goddess Lakshmi motifs and Kempu stones.",
        "price": Decimal("54000"),
        "image_url": "/images/temple_jewelry/temple_jewelry.png",
        "availability": "In Stock",
        "popularity": 96,
    },
    {
        "product_id": "SAJ-1004",
        "name": "Traditional South Indian Gold Kasu Mala",
        "category": "Temple Jewelry",
        "description": "A traditional South Indian Kasu Mala featuring beautifully embossed gold coin motifs, intricate craftsmanship, ruby and green stone accents, and delicate gold bead drops. A perfect choice for traditional occasions and festive celebrations.",
        "price": Decimal("52000"),
        "image_url": "/images/temple_jewelry/kasu_mala.png",
        "availability": "In Stock",
        "popularity": 95,
    },
    {
        "product_id": "SAJ-1005",
        "name": "Thanjavur Antique Gold Choker",
        "category": "Antique Jewelry",
        "description": "Matte-finish antique gold jewelry inspired by Thanjavur temple architecture.",
        "price": Decimal("39000"),
        "image_url": "/images/antique_jewelry/antique_jewelry.png",
        "availability": "In Stock",
        "popularity": 91,
    },
    {
        "product_id": "SAJ-1006",
        "name": "Heritage Antique Gold Necklace",
        "category": "Antique Jewelry",
        "description": "Intricately detailed antique gold necklace with traditional South Indian craftsmanship.",
        "price": Decimal("44500"),
        "image_url": "/images/antique_jewelry/antique_jewelry (2).png",
        "availability": "In Stock",
        "popularity": 90,
    },
    {
        "product_id": "SAJ-1007",
        "name": "Nakshi Temple Gold Bangles",
        "category": "Gold Bangles",
        "description": "Traditional 22K gold bridal bangles with intricate Nakshi carvings and lotus motifs.",
        "price": Decimal("28500"),
        "image_url": "/images/bangles/bangles.png",
        "availability": "In Stock",
        "popularity": 89,
    },
    {
        "product_id": "SAJ-1008",
        "name": "Kemp Stone Bridal Jhumka Earrings",
        "category": "Jhumka Earrings",
        "description": "Bell-shaped South Indian bridal jhumka earrings embellished with ruby Kemp stones and pearls.",
        "price": Decimal("14500"),
        "image_url": "/images/earrings/earrings.png",
        "availability": "In Stock",
        "popularity": 93,
    },
    {
        "product_id": "SAJ-1009",
        "name": "Heritage Temple Gold Ring",
        "category": "Gold Rings",
        "description": "Ornate 22K gold bridal ring with traditional filigree and temple-inspired detailing.",
        "price": Decimal("12800"),
        "image_url": "/images/rings/rings.png",
        "availability": "In Stock",
        "popularity": 85,
    },
    {
        "product_id": "SAJ-1010",
        "name": "Royal Kundan Bridal Necklace",
        "category": "Kundan Jewelry",
        "description": "Exquisite Kundan-set bridal jewelry crafted with uncut stones and gold foil artistry.",
        "price": Decimal("46000"),
        "image_url": "/images/kundan/kundan.png",
        "availability": "In Stock",
        "popularity": 92,
    },
    {
        "product_id": "SAJ-1011",
        "name": "Nethi Chutti Bridal Maang Tikka",
        "category": "Maang Tikka",
        "description": "Traditional South Indian Nethi Chutti maang tikka adorned with Kemp stones and pearl drops.",
        "price": Decimal("18500"),
        "image_url": "/images/maang_tikka/maang_thikka.png",
        "availability": "In Stock",
        "popularity": 88,
    },
    {
        "product_id": "SAJ-1012",
        "name": "Elegant Diamond Necklace",
        "category": "Diamond Jewelry",
        "description": "An elegant white-stone diamond-style necklace featuring a beautiful pear-shaped pendant and matching drop earrings. Perfect for weddings, receptions, and special occasions.",
        "price": Decimal("125000"),
        "image_url": "/images/diamond_jewelry/diamond_jewelry.png",
        "availability": "In Stock",
        "popularity": 94,
    },
    {
        "product_id": "SAJ-1013",
        "name": "Traditional South Indian Gold Necklace",
        "category": "Gold Necklaces",
        "description": "A traditional South Indian gold necklace featuring an intricate Lakshmi-inspired pendant, ruby and green stone accents, and delicate pearl drops.",
        "price": Decimal("48500"),
        "image_url": "/images/gold_necklace/gold_necklace.png",
        "availability": "In Stock",
        "popularity": 97,
    },
]


def seed_sample_products():
    """Insert sample South Indian bridal jewelry products into AnandhaProducts."""
    table = get_table(PRODUCTS_TABLE)
    inserted = 0
    for product in SAMPLE_PRODUCTS:
        table.put_item(Item=product)
        inserted += 1
    logger.info("Seeded %d sample products into %s.", inserted, PRODUCTS_TABLE)
    return inserted


# ---------------------------------------------------------------------------
# DynamoDB Helper Functions
# ---------------------------------------------------------------------------
def scan_all_items(table_name):
    """Scan all items from a DynamoDB table using pagination."""
    table = get_table(table_name)
    items = []
    response = table.scan()
    items.extend(response.get("Items", []))
    while "LastEvaluatedKey" in response:
        response = table.scan(ExclusiveStartKey=response["LastEvaluatedKey"])
        items.extend(response.get("Items", []))
    return items


def get_all_products():
    """Fetch all products from AnandhaProducts."""
    return scan_all_items(PRODUCTS_TABLE)


def get_product_by_id(product_id):
    """Fetch a single product by product_id."""
    table = get_table(PRODUCTS_TABLE)
    resp = table.get_item(Key={"product_id": product_id})
    return resp.get("Item")


def get_user_by_email(email):
    """Look up a user by email using the EmailIndex GSI."""
    table = get_table(USERS_TABLE)
    resp = table.query(
        IndexName=USERS_EMAIL_GSI,
        KeyConditionExpression=Key("email").eq(email.lower().strip()),
    )
    items = resp.get("Items", [])
    return items[0] if items else None


def get_user_by_id(user_id):
    """Fetch a user by user_id."""
    table = get_table(USERS_TABLE)
    resp = table.get_item(Key={"user_id": user_id})
    return resp.get("Item")


def get_user_wishlist_raw(user_id):
    """Return raw wishlist entries for a user."""
    table = get_table(WISHLISTS_TABLE)
    resp = table.query(KeyConditionExpression=Key("user_id").eq(user_id))
    return resp.get("Items", [])


def get_user_cart_raw(user_id):
    """Return raw cart entries for a user."""
    table = get_table(CARTS_TABLE)
    resp = table.query(KeyConditionExpression=Key("user_id").eq(user_id))
    return resp.get("Items", [])


def get_user_coupons(user_id):
    """Return all coupons belonging to a user."""
    table = get_table(COUPONS_TABLE)
    resp = table.scan(FilterExpression=Attr("user_id").eq(user_id))
    items = resp.get("Items", [])
    while "LastEvaluatedKey" in resp:
        resp = table.scan(
            FilterExpression=Attr("user_id").eq(user_id),
            ExclusiveStartKey=resp["LastEvaluatedKey"],
        )
        items.extend(resp.get("Items", []))
    return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)


def get_user_orders(user_id):
    """Return all orders for a user using UserOrdersIndex GSI."""
    table = get_table(ORDERS_TABLE)
    resp = table.query(
        IndexName=ORDERS_USER_GSI,
        KeyConditionExpression=Key("user_id").eq(user_id),
    )
    items = resp.get("Items", [])
    return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)


def build_cart_summary(user_id):
    """Compute cart items and server-side subtotal."""
    raw_cart = get_user_cart_raw(user_id)
    cart_items = []
    subtotal = Decimal("0")
    for entry in raw_cart:
        product = get_product_by_id(entry["product_id"])
        if not product:
            continue
        qty = int(entry.get("quantity", 1))
        price = Decimal(str(product["price"]))
        line_total = price * qty
        subtotal += line_total
        cart_items.append(
            {
                "product_id": product["product_id"],
                "name": product["name"],
                "category": product["category"],
                "price": price,
                "image_url": product.get("image_url", ""),
                "quantity": qty,
                "line_total": line_total,
            }
        )
    return cart_items, subtotal


# ---------------------------------------------------------------------------
# Amazon SNS Notification Helper
# ---------------------------------------------------------------------------
def send_order_sns_notification(order_id, total_amount, order_status, customer_name):
    """Send an order confirmation notification to Amazon SNS if configured."""
    if not SNS_TOPIC_ARN:
        logger.info(
            "SNS_TOPIC_ARN not configured. Skipping SNS notification for order %s.",
            order_id,
        )
        return False

    message = (
        f"Sri Anandha Jewelers - Order Confirmation\n"
        f"----------------------------------------\n"
        f"Order ID: {order_id}\n"
        f"Customer: {customer_name}\n"
        f"Total Amount: INR {total_amount}\n"
        f"Order Status: {order_status}\n"
        f"Payment Method: Cash on Delivery (COD)\n"
        f"Thank you for shopping with Sri Anandha Jewelers!"
    )
    try:
        sns_client.publish(
            TopicArn=SNS_TOPIC_ARN,
            Subject=f"Order Confirmed: {order_id} - Sri Anandha Jewelers",
            Message=message,
        )
        logger.info("SNS notification sent for order %s.", order_id)
        return True
    except (BotoCoreError, ClientError, NoCredentialsError) as err:
        logger.warning("Failed to send SNS notification for %s: %s", order_id, err)
        return False


# ---------------------------------------------------------------------------
# Traditional South Indian Jewelry Quiz (Answers stay strictly on server)
# ---------------------------------------------------------------------------
QUIZ_QUESTIONS = [
    {
        "id": 1,
        "question": "Which traditional South Indian necklace is crafted using gold coins embossed with Goddess Lakshmi?",
        "options": ["Kasu Mala", "Mango Mala", "Vanki", "Oddiyanam"],
        "answer": "Kasu Mala",
    },
    {
        "id": 2,
        "question": "What is the traditional South Indian bridal waist belt worn over a silk saree called?",
        "options": ["Jhumka", "Oddiyanam", "Haram", "Matti"],
        "answer": "Oddiyanam",
    },
    {
        "id": 3,
        "question": "Which jewelry piece is worn on the upper arm by South Indian brides?",
        "options": ["Vanki", "Kasu Mala", "Nethi Chutti", "Jimikki"],
        "answer": "Vanki",
    },
    {
        "id": 4,
        "question": "What are the traditional red stones commonly used in South Indian temple jewelry called?",
        "options": ["Sapphire", "Kempu Stones", "Opal", "Topaz"],
        "answer": "Kempu Stones",
    },
    {
        "id": 5,
        "question": "Which South Indian necklace features paisley or mango-shaped motifs?",
        "options": ["Kasu Mala", "Mango Mala", "Mullai Mottu Mala", "Guttapusalu"],
        "answer": "Mango Mala",
    },
    {
        "id": 6,
        "question": "What is the traditional forehead ornament worn by a South Indian bride?",
        "options": ["Nethi Chutti", "Vanki", "Oddiyanam", "Kangan"],
        "answer": "Nethi Chutti",
    },
    {
        "id": 7,
        "question": "Which craft technique involves detailed 3D embossing of deities on gold temple jewelry?",
        "options": ["Meenakari", "Nakshi", "Kundan", "Polki"],
        "answer": "Nakshi",
    },
    {
        "id": 8,
        "question": "What is a long traditional South Indian bridal necklace that reaches below the chest called?",
        "options": ["Choker", "Haram", "Bangle", "Stud"],
        "answer": "Haram",
    },
    {
        "id": 9,
        "question": "Which bell-shaped earrings are iconic in South Indian bridal attire?",
        "options": ["Hoops", "Jhumkas", "Ear Cuffs", "Drops"],
        "answer": "Jhumkas",
    },
    {
        "id": 10,
        "question": "Which city in Tamil Nadu is famous for both its silk sarees and traditional temple jewelry heritage?",
        "options": ["Kanchipuram", "Jaipur", "Surat", "Amritsar"],
        "answer": "Kanchipuram",
    },
]


# ---------------------------------------------------------------------------
# Public & Storefront Routes
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    """Render the Sri Anandha Jewelers home page."""
    products = []
    try:
        products = get_all_products()
    except (BotoCoreError, ClientError, NoCredentialsError) as err:
        logger.warning("Using sample products for home page: %s", err)
    if not products:
        products = SAMPLE_PRODUCTS
    featured_products = products[:4]
    bridal_collection = products[4:8]
    return render_template(
        "index.html",
        featured_products=featured_products,
        bridal_collection=bridal_collection,
    )


@app.route("/products")
def products():
    """Browse, search, filter, and sort jewelry products."""
    search_query = request.args.get("q", "").strip().lower()
    selected_category = request.args.get("category", "").strip()
    sort_by = request.args.get("sort", "").strip()

    all_items = []
    try:
        all_items = get_all_products()
    except (BotoCoreError, ClientError, NoCredentialsError) as err:
        logger.warning("Using sample products for catalog: %s", err)
    if not all_items:
        all_items = SAMPLE_PRODUCTS

    filtered = all_items
    if selected_category:
        filtered = [p for p in filtered if p.get("category") == selected_category]
    if search_query:
        filtered = [
            p
            for p in filtered
            if search_query in p.get("name", "").lower()
            or search_query in p.get("description", "").lower()
            or search_query in p.get("category", "").lower()
        ]

    def _numeric_price(item):
        raw = str(item.get("price", 0)).replace("₹", "").replace(",", "").strip()
        try:
            return Decimal(raw)
        except Exception:
            return Decimal("0")

    if sort_by == "price_asc":
        filtered.sort(key=_numeric_price)
    elif sort_by == "price_desc":
        filtered.sort(key=_numeric_price, reverse=True)
    elif sort_by == "name_asc":
        filtered.sort(key=lambda x: x.get("name", "").lower())
    elif sort_by == "name_desc":
        filtered.sort(key=lambda x: x.get("name", "").lower(), reverse=True)
    elif sort_by == "popularity":
        filtered.sort(key=lambda x: int(x.get("popularity", 0)), reverse=True)

    return render_template(
        "products.html",
        products=filtered,
        search_query=request.args.get("q", ""),
        selected_category=selected_category,
        sort_by=sort_by,
    )


@app.route("/product/<product_id>")
def product_details(product_id):
    """Display detailed view for a single jewelry piece."""
    try:
        product = get_product_by_id(product_id)
        if not product:
            abort(404)
        all_items = get_all_products()
        related = [
            p
            for p in all_items
            if p["product_id"] != product_id
            and p.get("category") == product.get("category")
        ][:3]
        if len(related) < 3:
            others = [p for p in all_items if p["product_id"] != product_id and p not in related]
            related.extend(others[: 3 - len(related)])
        return render_template("product_details.html", product=product, related_products=related)
    except (BotoCoreError, ClientError, NoCredentialsError) as err:
        flash(handle_aws_error(err, "Loading product details"), "danger")
        return redirect(url_for("products"))


@app.route("/images/<path:filename>")
def serve_image(filename):
    """Serve local jewelry images from the project-level images/ folder."""
    return send_from_directory(os.path.join(app.root_path, "images"), filename)


@app.route("/newsletter", methods=["POST"])
def newsletter():
    """Handle newsletter subscription."""
    email = request.form.get("email", "").strip()
    if not email or "@" not in email:
        flash("Please enter a valid email address.", "danger")
    else:
        flash("Thank you for subscribing to Sri Anandha Jewelers! Exclusive bridal previews await.", "success")
    return redirect(request.referrer or url_for("index"))


@app.route("/about")
def about():
    """Render About Us page."""
    return render_template("about.html")


@app.route("/contact", methods=["GET", "POST"])
def contact():
    """Render Contact Us page and handle inquiry form."""
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        message = request.form.get("message", "").strip()
        if not name or not email or not message:
            flash("Please fill in all required fields.", "danger")
        else:
            flash("Thank you for reaching out to Sri Anandha Jewelers. Our bridal concierge will contact you shortly.", "success")
            return redirect(url_for("contact"))
    return render_template("contact.html")


# ---------------------------------------------------------------------------
# Authentication Routes
# ---------------------------------------------------------------------------
@app.route("/register", methods=["GET", "POST"])
def register():
    """Register a new customer in AnandhaUsers."""
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not all([name, email, phone, password, confirm_password]):
            flash("All fields are required.", "danger")
            return render_template("register.html")

        if "@" not in email or "." not in email:
            flash("Please enter a valid email address.", "danger")
            return render_template("register.html")

        if len(password) < 6:
            flash("Password must be at least 6 characters long.", "danger")
            return render_template("register.html")

        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("register.html")

        try:
            existing_user = get_user_by_email(email)
            if existing_user:
                flash("An account with this email already exists. Please log in.", "warning")
                return redirect(url_for("login"))

            user_id = f"USR-{uuid.uuid4().hex[:10].upper()}"
            user_item = {
                "user_id": user_id,
                "name": name,
                "email": email,
                "phone": phone,
                "password_hash": generate_password_hash(password),
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            get_table(USERS_TABLE).put_item(Item=user_item)

            session["user_id"] = user_id
            session["user_name"] = name
            session["user_email"] = email
            flash(f"Welcome to Sri Anandha Jewelers, {name}!", "success")
            return redirect(url_for("dashboard"))
        except (BotoCoreError, ClientError, NoCredentialsError) as err:
            flash(handle_aws_error(err, "User registration"), "danger")

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    """Authenticate an existing customer."""
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not email or not password:
            flash("Please enter both email and password.", "danger")
            return render_template("login.html")

        try:
            user = get_user_by_email(email)
            if not user or not check_password_hash(user["password_hash"], password):
                flash("Invalid email or password.", "danger")
                return render_template("login.html")

            session["user_id"] = user["user_id"]
            session["user_name"] = user["name"]
            session["user_email"] = user["email"]
            flash(f"Welcome back, {user['name']}!", "success")

            next_url = request.args.get("next")
            if next_url and next_url.startswith("/"):
                return redirect(next_url)
            return redirect(url_for("dashboard"))
        except (BotoCoreError, ClientError, NoCredentialsError) as err:
            flash(handle_aws_error(err, "User login"), "danger")

    return render_template("login.html")


@app.route("/logout")
def logout():
    """Log out the current user and clear session."""
    session.clear()
    flash("You have been logged out securely.", "info")
    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# Wishlist Routes
# ---------------------------------------------------------------------------
@app.route("/wishlist")
@login_required
def wishlist():
    """Display the logged-in user's private wishlist."""
    items = []
    try:
        raw = get_user_wishlist_raw(session["user_id"])
        for entry in raw:
            product = get_product_by_id(entry["product_id"])
            if product:
                items.append(product)
    except (BotoCoreError, ClientError, NoCredentialsError) as err:
        flash(handle_aws_error(err, "Loading wishlist"), "danger")
    return render_template("wishlist.html", wishlist_items=items)


@app.route("/wishlist/add/<product_id>", methods=["POST"])
@login_required
def add_to_wishlist(product_id):
    """Add a product to the user's wishlist, preventing duplicates."""
    try:
        product = get_product_by_id(product_id)
        if not product:
            flash("Product not found.", "danger")
            return redirect(url_for("products"))

        table = get_table(WISHLISTS_TABLE)
        existing = table.get_item(
            Key={"user_id": session["user_id"], "product_id": product_id}
        ).get("Item")

        if existing:
            flash(f"{product['name']} is already in your wishlist.", "info")
        else:
            table.put_item(
                Item={
                    "user_id": session["user_id"],
                    "product_id": product_id,
                    "added_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            flash(f"Added {product['name']} to your wishlist.", "success")
    except (BotoCoreError, ClientError, NoCredentialsError) as err:
        flash(handle_aws_error(err, "Adding to wishlist"), "danger")

    return redirect(request.referrer or url_for("wishlist"))


@app.route("/wishlist/remove/<product_id>", methods=["POST"])
@login_required
def remove_from_wishlist(product_id):
    """Remove a product from the user's wishlist."""
    try:
        get_table(WISHLISTS_TABLE).delete_item(
            Key={"user_id": session["user_id"], "product_id": product_id}
        )
        flash("Item removed from your wishlist.", "info")
    except (BotoCoreError, ClientError, NoCredentialsError) as err:
        flash(handle_aws_error(err, "Removing from wishlist"), "danger")
    return redirect(url_for("wishlist"))


@app.route("/wishlist/move-to-cart/<product_id>", methods=["POST"])
@login_required
def move_wishlist_to_cart(product_id):
    """Move a wishlist item into the user's shopping cart."""
    try:
        cart_table = get_table(CARTS_TABLE)
        existing = cart_table.get_item(
            Key={"user_id": session["user_id"], "product_id": product_id}
        ).get("Item")

        new_qty = int(existing.get("quantity", 0)) + 1 if existing else 1
        cart_table.put_item(
            Item={
                "user_id": session["user_id"],
                "product_id": product_id,
                "quantity": new_qty,
                "added_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        get_table(WISHLISTS_TABLE).delete_item(
            Key={"user_id": session["user_id"], "product_id": product_id}
        )
        flash("Moved item from wishlist to your shopping cart.", "success")
    except (BotoCoreError, ClientError, NoCredentialsError) as err:
        flash(handle_aws_error(err, "Moving item to cart"), "danger")
    return redirect(url_for("wishlist"))


# ---------------------------------------------------------------------------
# Shopping Cart Routes
# ---------------------------------------------------------------------------
@app.route("/cart")
@login_required
def cart():
    """Display the logged-in user's shopping cart."""
    cart_items = []
    subtotal = Decimal("0")
    try:
        cart_items, subtotal = build_cart_summary(session["user_id"])
    except (BotoCoreError, ClientError, NoCredentialsError) as err:
        flash(handle_aws_error(err, "Loading cart"), "danger")
    return render_template("cart.html", cart_items=cart_items, subtotal=subtotal)


@app.route("/cart/add/<product_id>", methods=["POST"])
@login_required
def add_to_cart(product_id):
    """Add a product to the user's cart."""
    try:
        product = get_product_by_id(product_id)
        if not product:
            flash("Product not found.", "danger")
            return redirect(url_for("products"))

        qty_to_add = max(1, int(request.form.get("quantity", 1)))
        cart_table = get_table(CARTS_TABLE)
        existing = cart_table.get_item(
            Key={"user_id": session["user_id"], "product_id": product_id}
        ).get("Item")

        new_qty = (int(existing.get("quantity", 0)) if existing else 0) + qty_to_add
        cart_table.put_item(
            Item={
                "user_id": session["user_id"],
                "product_id": product_id,
                "quantity": new_qty,
                "added_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        flash(f"Added {product['name']} to your cart.", "success")
    except (ValueError, BotoCoreError, ClientError, NoCredentialsError) as err:
        flash(handle_aws_error(err, "Adding to cart"), "danger")

    return redirect(request.referrer or url_for("cart"))


@app.route("/cart/update/<product_id>", methods=["POST"])
@login_required
def update_cart(product_id):
    """Update item quantity in the cart."""
    try:
        quantity = int(request.form.get("quantity", 1))
        cart_table = get_table(CARTS_TABLE)
        if quantity <= 0:
            cart_table.delete_item(
                Key={"user_id": session["user_id"], "product_id": product_id}
            )
            flash("Item removed from cart.", "info")
        else:
            cart_table.update_item(
                Key={"user_id": session["user_id"], "product_id": product_id},
                UpdateExpression="SET quantity = :q",
                ExpressionAttributeValues={":q": quantity},
            )
            flash("Cart updated.", "success")
    except (ValueError, BotoCoreError, ClientError, NoCredentialsError) as err:
        flash(handle_aws_error(err, "Updating cart"), "danger")
    return redirect(url_for("cart"))


@app.route("/cart/remove/<product_id>", methods=["POST"])
@login_required
def remove_from_cart(product_id):
    """Remove a product from the cart."""
    try:
        get_table(CARTS_TABLE).delete_item(
            Key={"user_id": session["user_id"], "product_id": product_id}
        )
        flash("Item removed from cart.", "info")
    except (BotoCoreError, ClientError, NoCredentialsError) as err:
        flash(handle_aws_error(err, "Removing from cart"), "danger")
    return redirect(url_for("cart"))


# ---------------------------------------------------------------------------
# Traditional Jewelry Quiz & Coupon Reward
# ---------------------------------------------------------------------------
@app.route("/quiz")
@login_required
def quiz():
    """Render the interactive South Indian jewelry quiz (without exposing answers)."""
    safe_questions = [
        {"id": q["id"], "question": q["question"], "options": q["options"]}
        for q in QUIZ_QUESTIONS
    ]
    return render_template("quiz.html", questions=safe_questions)


@app.route("/quiz/submit", methods=["POST"])
@login_required
def submit_quiz():
    """Evaluate quiz answers on the server and award a 10% coupon if score >= 7."""
    data = request.get_json(silent=True) or {}
    submitted_answers = data.get("answers", {})

    score = 0
    for q in QUIZ_QUESTIONS:
        qid = str(q["id"])
        if submitted_answers.get(qid) == q["answer"]:
            score += 1

    passed = score >= 7
    coupon_code = None

    if passed:
        coupon_code = f"ANANDHA10{secrets.token_hex(2).upper()}"
        try:
            get_table(COUPONS_TABLE).put_item(
                Item={
                    "coupon_code": coupon_code,
                    "user_id": session["user_id"],
                    "discount_percentage": Decimal("10"),
                    "status": "unused",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "used_at": "",
                }
            )
        except (BotoCoreError, ClientError, NoCredentialsError) as err:
            return jsonify(
                {
                    "score": score,
                    "total": len(QUIZ_QUESTIONS),
                    "passed": True,
                    "error": handle_aws_error(err, "Saving quiz coupon"),
                }
            ), 500

    return jsonify(
        {
            "score": score,
            "total": len(QUIZ_QUESTIONS),
            "passed": passed,
            "coupon_code": coupon_code,
        }
    )


# ---------------------------------------------------------------------------
# Dashboard, Checkout & Orders
# ---------------------------------------------------------------------------
@app.route("/dashboard")
@login_required
def dashboard():
    """Render the customer dashboard with profile, coupons, and orders."""
    user = None
    coupons = []
    orders = []
    try:
        user = get_user_by_id(session["user_id"])
        coupons = get_user_coupons(session["user_id"])
        orders = get_user_orders(session["user_id"])
    except (BotoCoreError, ClientError, NoCredentialsError) as err:
        flash(handle_aws_error(err, "Loading dashboard"), "danger")

    return render_template(
        "dashboard.html",
        user=user,
        coupons=coupons,
        orders=orders,
    )


@app.route("/checkout", methods=["GET", "POST"])
@login_required
def checkout():
    """Handle checkout, server-side coupon validation, order creation, and SNS notification."""
    try:
        cart_items, subtotal = build_cart_summary(session["user_id"])
    except (BotoCoreError, ClientError, NoCredentialsError) as err:
        flash(handle_aws_error(err, "Loading checkout"), "danger")
        return redirect(url_for("cart"))

    if not cart_items:
        flash("Your cart is empty. Add jewelry before proceeding to checkout.", "warning")
        return redirect(url_for("products"))

    user = None
    coupons = []
    try:
        user = get_user_by_id(session["user_id"])
        coupons = [c for c in get_user_coupons(session["user_id"]) if c.get("status") == "unused"]
    except (BotoCoreError, ClientError, NoCredentialsError):
        pass

    if request.method == "POST":
        customer_name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        phone = request.form.get("phone", "").strip()
        address = request.form.get("address", "").strip()
        city = request.form.get("city", "").strip()
        state = request.form.get("state", "").strip()
        pincode = request.form.get("pincode", "").strip()
        coupon_code = request.form.get("coupon_code", "").strip().upper()

        if not all([customer_name, email, phone, address, city, state, pincode]):
            flash("Please fill in all delivery address fields.", "danger")
            return render_template(
                "checkout.html", cart_items=cart_items, subtotal=subtotal, user=user, coupons=coupons
            )

        discount = Decimal("0")
        applied_coupon = ""

        # Server-side coupon validation
        if coupon_code:
            try:
                coupon_resp = get_table(COUPONS_TABLE).get_item(Key={"coupon_code": coupon_code})
                coupon = coupon_resp.get("Item")
                if not coupon:
                    flash("Invalid coupon code.", "danger")
                    return render_template(
                        "checkout.html", cart_items=cart_items, subtotal=subtotal, user=user, coupons=coupons
                    )
                if coupon.get("user_id") != session["user_id"]:
                    flash("This coupon does not belong to your account.", "danger")
                    return render_template(
                        "checkout.html", cart_items=cart_items, subtotal=subtotal, user=user, coupons=coupons
                    )
                if coupon.get("status") != "unused":
                    flash("This coupon has already been used.", "danger")
                    return render_template(
                        "checkout.html", cart_items=cart_items, subtotal=subtotal, user=user, coupons=coupons
                    )

                pct = Decimal(str(coupon.get("discount_percentage", 10)))
                discount = (subtotal * pct / Decimal("100")).quantize(Decimal("1"))
                applied_coupon = coupon_code
            except (BotoCoreError, ClientError, NoCredentialsError) as err:
                flash(handle_aws_error(err, "Validating coupon"), "danger")
                return render_template(
                    "checkout.html", cart_items=cart_items, subtotal=subtotal, user=user, coupons=coupons
                )

        total_amount = max(Decimal("0"), subtotal - discount)
        order_id = f"ORD-{uuid.uuid4().hex[:8].upper()}"
        order_status = "Confirmed"

        try:
            # Conditionally mark coupon as used to prevent duplicate redemption
            if applied_coupon:
                get_table(COUPONS_TABLE).update_item(
                    Key={"coupon_code": applied_coupon},
                    UpdateExpression="SET #st = :used, used_at = :now",
                    ConditionExpression="attribute_exists(coupon_code) AND #st = :unused AND user_id = :uid",
                    ExpressionAttributeNames={"#st": "status"},
                    ExpressionAttributeValues={
                        ":used": "used",
                        ":unused": "unused",
                        ":now": datetime.now(timezone.utc).isoformat(),
                        ":uid": session["user_id"],
                    },
                )

            order_item = {
                "order_id": order_id,
                "user_id": session["user_id"],
                "items": [
                    {
                        "product_id": i["product_id"],
                        "name": i["name"],
                        "quantity": i["quantity"],
                        "price": i["price"],
                    }
                    for i in cart_items
                ],
                "subtotal": subtotal,
                "discount": discount,
                "total_amount": total_amount,
                "coupon_code": applied_coupon,
                "delivery_address": {
                    "name": customer_name,
                    "email": email,
                    "phone": phone,
                    "address": address,
                    "city": city,
                    "state": state,
                    "pincode": pincode,
                },
                "payment_method": "Cash on Delivery (COD)",
                "order_status": order_status,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            get_table(ORDERS_TABLE).put_item(Item=order_item)

            # Clear user's cart
            cart_table = get_table(CARTS_TABLE)
            for item in cart_items:
                cart_table.delete_item(
                    Key={"user_id": session["user_id"], "product_id": item["product_id"]}
                )

            # Send Amazon SNS notification (non-blocking if unconfigured)
            send_order_sns_notification(order_id, total_amount, order_status, customer_name)

            return redirect(url_for("order_success", order_id=order_id))
        except (BotoCoreError, ClientError, NoCredentialsError) as err:
            flash(handle_aws_error(err, "Placing order"), "danger")

    return render_template(
        "checkout.html", cart_items=cart_items, subtotal=subtotal, user=user, coupons=coupons
    )


@app.route("/order-success/<order_id>")
@login_required
def order_success(order_id):
    """Display order confirmation page."""
    try:
        order = get_table(ORDERS_TABLE).get_item(Key={"order_id": order_id}).get("Item")
        if not order or order.get("user_id") != session["user_id"]:
            abort(404)
        return render_template("order_success.html", order=order)
    except (BotoCoreError, ClientError, NoCredentialsError) as err:
        flash(handle_aws_error(err, "Loading order confirmation"), "danger")
        return redirect(url_for("dashboard"))


@app.route("/orders")
@login_required
def orders():
    """Display the logged-in user's order history."""
    user_orders = []
    try:
        user_orders = get_user_orders(session["user_id"])
    except (BotoCoreError, ClientError, NoCredentialsError) as err:
        flash(handle_aws_error(err, "Loading orders"), "danger")
    return render_template("orders.html", orders=user_orders)


# ---------------------------------------------------------------------------
# Error Handlers
# ---------------------------------------------------------------------------
@app.errorhandler(404)
def page_not_found(e):
    return render_template("404.html"), 404


# ---------------------------------------------------------------------------
# Application Entry Point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    if "--seed" in sys.argv:
        try:
            count = seed_sample_products()
            print(f"Successfully seeded {count} sample products into {PRODUCTS_TABLE}.")
        except Exception as exc:
            print(f"Error seeding products: {exc}")
            sys.exit(1)
    else:
        app.run(host="0.0.0.0", port=5000, debug=os.environ.get("FLASK_ENV") == "development")
