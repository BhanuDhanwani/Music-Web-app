import json
import os
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key, Attr
from botocore.exceptions import ClientError


# =========================
# Configuration
# =========================

REGION = os.environ.get("REGION", "us-west-2")
LOGIN_TABLE = os.environ.get("LOGIN_TABLE", "login")
MUSIC_TABLE = os.environ.get("MUSIC_TABLE", "music")
SUBSCRIPTIONS_TABLE = os.environ.get("SUBSCRIPTIONS_TABLE", "subscriptions")
BUCKET_NAME = os.environ.get("BUCKET_NAME", "s4105617-music-images-a2-v2")

dynamodb = boto3.resource("dynamodb", region_name=REGION)
s3 = boto3.client("s3", region_name=REGION)

login_table = dynamodb.Table(LOGIN_TABLE)
music_table = dynamodb.Table(MUSIC_TABLE)
subscriptions_table = dynamodb.Table(SUBSCRIPTIONS_TABLE)


# =========================
# Helpers
# =========================

def clean_text(value):
    if value is None:
        return ""
    return str(value).strip()


def clean_email(value):
    if value is None:
        return ""
    return str(value).strip().lower()


def convert_decimals(obj):
    if isinstance(obj, list):
        return [convert_decimals(item) for item in obj]
    if isinstance(obj, dict):
        return {key: convert_decimals(value) for key, value in
obj.items()}
    if isinstance(obj, Decimal):
        if obj % 1 == 0:
            return int(obj)
        return float(obj)
    return obj


def make_response(status_code, body):
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Content-Type,Authorization,X-Amz-Date,X-Api-Key,X-Amz-Security-Token",
            "Access-Control-Allow-Methods": "GET,POST,DELETE,OPTIONS"
        },
        "body": json.dumps(convert_decimals(body))
    }


def parse_body(event):
    body = event.get("body")

    if not body:
        return {}

    if isinstance(body, dict):
        return body

    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return {}


def get_query_params(event):
    return event.get("queryStringParameters") or {}


def generate_image_url(image_key, expires_in=3600):
    if not image_key:
        return ""

    return s3.generate_presigned_url(
        ClientMethod="get_object",
        Params={
            "Bucket": BUCKET_NAME,
            "Key": image_key
        },
        ExpiresIn=expires_in
    )


def attach_presigned_urls(items):
    output = []

    for item in items:
        clean_item = convert_decimals(item)
        image_key = clean_item.get("image_key", "")

        if image_key:
            clean_item["presigned_image_url"] = generate_image_url(image_key)
        else:
            clean_item["presigned_image_url"] = clean_item.get("image_url", "")

        output.append(clean_item)

    return output


def scan_all_music():
    response = music_table.scan()
    items = response.get("Items", [])

    while "LastEvaluatedKey" in response:
        response = music_table.scan(
            ExclusiveStartKey=response["LastEvaluatedKey"]
        )
        items.extend(response.get("Items", []))

    return items


# =========================
# Login
# =========================

def validate_login_api(body):
    email = clean_email(body.get("email"))
    password = clean_text(body.get("password"))

    if not email or not password:
        return make_response(400, {
            "success": False,
            "message": "email and password are required"
        })

    response = login_table.get_item(Key={"email": email})
    item = response.get("Item")

    if not item:
        return make_response(401, {
            "success": False,
            "message": "email or password is invalid"
        })

    if item.get("password") != password:
        return make_response(401, {
            "success": False,
            "message": "email or password is invalid"
        })

    return make_response(200, {
        "success": True,
        "message": "login successful",
        "email": email,
        "user_name": item.get("user_name", "")
    })


# =========================
# Register
# =========================

def register_user_api(body):
    email = clean_email(body.get("email"))
    user_name = clean_text(body.get("user_name"))
    password = clean_text(body.get("password"))

    if not email or not user_name or not password:
        return make_response(400, {
            "success": False,
            "message": "email, user_name and password are required"
        })

    try:
        login_table.put_item(
            Item={
                "email": email,
                "user_name": user_name,
                "password": password
            },
            ConditionExpression="attribute_not_exists(email)"
        )

        return make_response(201, {
            "success": True,
            "message": "registration successful"
        })

    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return make_response(409, {
                "success": False,
                "message": "The email already exists"
            })

        raise


# =========================
# Music Query
# =========================

def query_music_api(params):
    title = clean_text(params.get("title"))
    artist = clean_text(params.get("artist"))
    album = clean_text(params.get("album"))
    year_raw = clean_text(params.get("year"))

    if not any([title, artist, album, year_raw]):
        return make_response(400, {
            "success": False,
            "message": "At least one field must be completed.",
            "items": []
        })

    if year_raw and not year_raw.isdigit():
        return make_response(400, {
            "success": False,
            "message": "Year must be numeric. Please enter a valid year.",
            "items": []
        })

    year = int(year_raw) if year_raw else None

    items = []

    try:
        # 1. Artist + Album -> AlbumLSI
        if artist and album and not title and year is None:
            response = music_table.query(
                IndexName="AlbumLSI",
                KeyConditionExpression=Key("artist").eq(artist) & Key("album").eq(album)
            )
            items = response.get("Items", [])

        # 2. Artist only -> base table query
        elif artist and not title and year is None and not album:
            response = music_table.query(
                KeyConditionExpression=Key("artist").eq(artist)
            )
            items = response.get("Items", [])

        # 3. Title only -> TitleGSI
        elif title and not artist and year is None and not album:
            response = music_table.query(
                IndexName="TitleGSI",
                KeyConditionExpression=Key("title").eq(title)
            )
            items = response.get("Items", [])

        # 4. Year only -> YearGSI
        elif year is not None and not artist and not title and not album:
            response = music_table.query(
                IndexName="YearGSI",
                KeyConditionExpression=Key("year").eq(year)
            )
            items = response.get("Items", [])

        # 5. Artist + Year -> YearGSI then filter
        elif artist and year is not None and not title and not album:
            response = music_table.query(
                IndexName="YearGSI",
                KeyConditionExpression=Key("year").eq(year)
            )
            items = [
                item for item in response.get("Items", [])
                if item.get("artist") == artist
            ]

        # 6. Other combinations -> Scan with filter
        else:
            filter_expr = None

            if title:
                filter_expr = Attr("title").eq(title)

            if artist:
                expr = Attr("artist").eq(artist)
                filter_expr = expr if filter_expr is None else filter_expr
& expr

            if year is not None:
                expr = Attr("year").eq(year)
                filter_expr = expr if filter_expr is None else filter_expr
& expr

            if album:
                expr = Attr("album").eq(album)
                filter_expr = expr if filter_expr is None else filter_expr
& expr

            response = music_table.scan(FilterExpression=filter_expr)
            items = response.get("Items", [])

    except ClientError as e:
        return make_response(500, {
            "success": False,
            "message": "DynamoDB query error",
            "error": str(e)
        })

    # Case-insensitive fallback if exact query found nothing
    if not items:
        all_items = scan_all_music()
        filtered_items = []

        for item in all_items:
            match = True

            if title and item.get("title", "").lower() != title.lower():
                match = False

            if artist and item.get("artist", "").lower() !=
artist.lower():
                match = False

            if album and item.get("album", "").lower() != album.lower():
                match = False

            if year is not None and int(item.get("year")) != year:
                match = False

            if match:
                filtered_items.append(item)

        items = filtered_items

    if not items:
        return make_response(404, {
            "success": False,
            "message": "No result is retrieved. Please query again",
            "items": []
        })

    items = attach_presigned_urls(items)

    return make_response(200, {
        "success": True,
        "message": "query successful",
        "number_of_songs_found": len(items),
        "items": items
    })


# =========================
# Subscriptions
# =========================

def get_subscriptions_api(params):
    email = clean_email(params.get("email"))

    if not email:
        return make_response(400, {
            "success": False,
            "message": "email is required",
            "items": []
        })

    response = subscriptions_table.query(
        KeyConditionExpression=Key("email").eq(email)
    )

    items = attach_presigned_urls(response.get("Items", []))

    return make_response(200, {
        "success": True,
        "items": items
    })


def add_subscription_api(body):
    email = clean_email(body.get("email"))

    title = clean_text(body.get("title"))
    artist = clean_text(body.get("artist"))
    album = clean_text(body.get("album"))
    year_raw = clean_text(body.get("year"))

    image_key = clean_text(body.get("image_key"))
    image_url = clean_text(body.get("image_url"))

    if not email or not title or not artist or not year_raw or not album:
        return make_response(400, {
            "success": False,
            "message": "email, title, artist, year and album are required"
        })

    if not year_raw.isdigit():
        return make_response(400, {
            "success": False,
            "message": "year must be numeric"
        })

    year = int(year_raw)

    subscription_item = {
        "email": email,
        "artist_title_year": f"{artist}#{title}#{year}",
        "artist": artist,
        "title": title,
        "year": year,
        "album": album,
        "image_key": image_key,
        "image_url": image_url
    }

    try:
        subscriptions_table.put_item(
            Item=subscription_item,
            ConditionExpression="attribute_not_exists(email) AND attribute_not_exists(artist_title_year)"
        )

        return make_response(201, {
            "success": True,
            "message": "subscription added"
        })

    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return make_response(409, {
                "success": False,
                "message": "subscription already exists"
            })

        raise


def remove_subscription_api(event):
    params = get_query_params(event)
    body = parse_body(event)

    email = clean_email(body.get("email") or params.get("email"))
    artist = clean_text(body.get("artist") or params.get("artist"))
    title = clean_text(body.get("title") or params.get("title"))
    year_raw = clean_text(body.get("year") or params.get("year"))

    if not email or not artist or not title or not year_raw:
        return make_response(400, {
            "success": False,
            "message": "email, artist, title and year are required"
        })

    if not year_raw.isdigit():
        return make_response(400, {
            "success": False,
            "message": "year must be numeric"
        })

    year = int(year_raw)
    artist_title_year = f"{artist}#{title}#{year}"

    subscriptions_table.delete_item(
        Key={
            "email": email,
            "artist_title_year": artist_title_year
        }
    )

    return make_response(200, {
        "success": True,
        "message": "subscription removed"
    })


# =========================
# Lambda Handler
# =========================

def lambda_handler(event, context):
    method = event.get("httpMethod", "")
    path = event.get("path", "")

    # Handles CORS preflight
    if method == "OPTIONS":
        return make_response(200, {
            "success": True,
            "message": "CORS preflight successful"
        })

    try:
        if path.endswith("/login") and method == "POST":
            return validate_login_api(parse_body(event))

        if path.endswith("/register") and method == "POST":
            return register_user_api(parse_body(event))

        if path.endswith("/music") and method == "GET":
            return query_music_api(get_query_params(event))

        if path.endswith("/subscriptions") and method == "GET":
            return get_subscriptions_api(get_query_params(event))

        if path.endswith("/subscriptions") and method == "POST":
            return add_subscription_api(parse_body(event))

        if path.endswith("/subscriptions") and method == "DELETE":
            return remove_subscription_api(event)

        return make_response(404, {
            "success": False,
            "message": f"No route found for {method} {path}"
        })

    except Exception as e:
        return make_response(500, {
            "success": False,
            "message": "Internal server error",
            "error": str(e)
        })
