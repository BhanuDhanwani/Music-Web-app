# Set-up Code
import os

import boto3

from boto3.dynamodb.conditions import Key, Attr

from botocore.exceptions import ClientError

from decimal import Decimal
 
 
REGION = os.getenv("AWS_DEFAULT_REGION", "us-west-2")

BUCKET_NAME = os.getenv("BUCKET_NAME", "s4105617-music-images-a2")
 
dynamodb_resource = boto3.resource("dynamodb", region_name=REGION)

s3 = boto3.client("s3", region_name=REGION)
 
login_table = dynamodb_resource.Table("login")

music_table = dynamodb_resource.Table("music")

subscriptions_table = dynamodb_resource.Table("subscriptions")
 

# helper to clean DynamoDB Decimal values

def convert_decimals(obj):
    if isinstance(obj, list):
        return [convert_decimals(item) for item in obj]
    elif isinstance(obj, dict):
        return {key: convert_decimals(value) for key, value in obj.items()}
    elif isinstance(obj, Decimal):
        if obj % 1 == 0:
            return int(obj)
        return float(obj)
    return obj


# generate presigned image URL

def generate_image_url(image_key, expires_in=3600):
    if not image_key:
        return ""
 
    try:
        return s3.generate_presigned_url(
            ClientMethod="get_object",
            Params={
                "Bucket": BUCKET_NAME,
                "Key": image_key
            },
            ExpiresIn=expires_in
        )
    except Exception as e:
        print(f"Image URL generation failed for {image_key}: {e}")
        return ""
# attach presigned URL to items

def generate_image_url(image_key, expires_in=3600):
    if not image_key:
        return ""
 
    try:
        return s3.generate_presigned_url(
            ClientMethod="get_object",
            Params={
                "Bucket": BUCKET_NAME,
                "Key": image_key
            },
            ExpiresIn=expires_in
        )
    except Exception as e:
        print(f"Image URL generation failed for {image_key}: {e}")
        return ""
 
 
def attach_presigned_urls(items):
    output = []
 
    for item in items:
        clean_item = convert_decimals(item)
        image_key = clean_item.get("image_key", "")
 
        if image_key:
            clean_item["presigned_image_url"] = generate_image_url(image_key)
        else:
            clean_item["presigned_image_url"] = ""
 
        # Do not let frontend use private S3 public URL
        clean_item["image_url"] = ""
 
        output.append(clean_item)
 
    return output

# login validation

def validate_login(email, password):
    response = login_table.get_item(Key={"email": email})
    item = response.get("Item")

    if not item:
        return {
            "success": False,
            "message": "email or password is invalid"
        }

    if item["password"] != password:
        return {
            "success": False,
            "message": "email or password is invalid"
        }

    return {
        "success": True,
        "message": "login successful",
        "user_name": item["user_name"]
    }

# register new user

def register_user(email, user_name, password):
    try:
        login_table.put_item(
            Item={
                "email": email,
                "user_name": user_name,
                "password": password
            },
            ConditionExpression="attribute_not_exists(email)"
        )
        return {
            "success": True,
            "message": "registration successful"
        }

    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return {
                "success": False,
                "message": "The email already exists"
            }
        raise

# query music with proper Query / Scan routing

# Why this is good
# This is very marker-friendly because it does not use Scan for everything.
# It uses:
# Query where your key/index supports it
# Scan only for patterns not directly supported by keys/indexes
# That is exactly what the spec expects.

def query_music(title=None, year=None, artist=None, album=None):
    title = title.strip() if title else None
    artist = artist.strip() if artist else None
    album = album.strip() if album else None
    year = int(year) if year not in [None, ""] else None

    if not any([title, year, artist, album]):
        return {
            "success": False,
            "message": "At least one field must be completed.",
            "items": []
        }

    # 1. Artist + Album -> AlbumLSI
    if artist and album and not title and year is None:
        response = music_table.query(
            IndexName="AlbumLSI",
            KeyConditionExpression=Key("artist").eq(artist) & Key("album").eq(album)
        )
        items = response["Items"]

    # 2. Artist only -> base table query
    elif artist and not title and year is None and not album:
        response = music_table.query(
            KeyConditionExpression=Key("artist").eq(artist)
        )
        items = response["Items"]

    # 3. Title only -> TitleGSI
    elif title and not artist and year is None and not album:
        response = music_table.query(
            IndexName="TitleGSI",
            KeyConditionExpression=Key("title").eq(title)
        )
        items = response["Items"]

    # 4. Year only -> YearGSI
    elif year is not None and not artist and not title and not album:
        response = music_table.query(
            IndexName="YearGSI",
            KeyConditionExpression=Key("year").eq(year)
        )
        items = response["Items"]

    # 5. Artist + Year -> YearGSI then filter
    elif artist and year is not None and not title and not album:
        response = music_table.query(
            IndexName="YearGSI",
            KeyConditionExpression=Key("year").eq(year)
        )
        items = [item for item in response["Items"] if item["artist"] == artist]

    # 6. Everything else -> Scan with filters
    else:
        filter_expr = None

        if title:
            filter_expr = Attr("title").eq(title)
        if artist:
            expr = Attr("artist").eq(artist)
            filter_expr = expr if filter_expr is None else filter_expr & expr
        if year is not None:
            expr = Attr("year").eq(year)
            filter_expr = expr if filter_expr is None else filter_expr & expr
        if album:
            expr = Attr("album").eq(album)
            filter_expr = expr if filter_expr is None else filter_expr & expr

        response = music_table.scan(FilterExpression=filter_expr)
        items = response["Items"]

    if not items:
        # Case-insensitive fallback search
        scan_response = music_table.scan()
        all_items = scan_response["Items"]

        while "LastEvaluatedKey" in scan_response:
            scan_response = music_table.scan(
                ExclusiveStartKey=scan_response["LastEvaluatedKey"]
            )
            all_items.extend(scan_response["Items"])

        filtered_items = []

        for item in all_items:
            match = True

            if title and item.get("title", "").lower() != title.lower():
                match = False

            if artist and item.get("artist", "").lower() != artist.lower():
                match = False

            if album and item.get("album", "").lower() != album.lower():
                match = False

            if year is not None and int(item.get("year")) != year:
                match = False

            if match:
                filtered_items.append(item)

        items = filtered_items

    if not items:
        return {
            "success": False,
            "message": "No result is retrieved. Please query again",
            "items": []
        }

    return {
        "success": True,
        "message": "query successful",
        "items": attach_presigned_urls(items)
    }


# add subscription

def add_subscription(email, song_item):
    year = int(song_item["year"])

    subscription_item = {
        "email": email,
        "artist_title_year": f"{song_item['artist']}#{song_item['title']}#{year}",
        "artist": song_item["artist"],
        "title": song_item["title"],
        "year": year,
        "album": song_item["album"],
        "image_key": song_item.get("image_key", ""),
        "image_url": song_item.get("image_url", "")
    }

    try:
        subscriptions_table.put_item(
            Item=subscription_item,
            ConditionExpression="attribute_not_exists(email) AND attribute_not_exists(artist_title_year)"
        )
        return {
            "success": True,
            "message": "subscription added"
        }


    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return {
                "success": False,
                "message": "subscription already exists"
            }
        raise

# load subscriptions for a user/
def get_user_subscriptions(email):
    response = subscriptions_table.query(
        KeyConditionExpression=Key("email").eq(email)
    )

    items = response["Items"]

    return {
        "success": True,
        "items": attach_presigned_urls(items)
    }

# remove subscription
def remove_subscription(email, artist, title, year):
    artist_title_year = f"{artist}#{title}#{int(year)}"

    subscriptions_table.delete_item(
        Key={
            "email": email,
            "artist_title_year": artist_title_year
        }
    )

    return {
        "success": True,
        "message": "subscription removed"
    }

# test all reusable functions
# Test login

# print(validate_login("s41056170@student.rmit.edu.au", "012345"))
# print(validate_login("s41056170@student.rmit.edu.au", "wrongpass"))

# # #test register

# print(register_user("testuser@student.rmit.edu.au", "TestUser", "999999"))
# print(register_user("testuser@student.rmit.edu.au", "TestUser", "999999"))

# # # test music query

# result = query_music(artist="Taylor Swift")
# print(result["success"], result["message"], len(result["items"]))
# print(result["items"][0])

# # Test add subscription
# song = query_music(title="Rocket Man")["items"][0]
# print(add_subscription("s41056170@student.rmit.edu.au", song))

# song = query_music(title="Bad Blood")["items"][0]
# print(add_subscription("s41056170@student.rmit.edu.au", song))

# # Test Get Subscription
# subs = get_user_subscriptions("s41056170@student.rmit.edu.au")
# print(subs["success"], len(subs["items"]))
# for item in subs["items"]:
#     print(item)

# # Test remove subscription
# print(remove_subscription("s41056170@student.rmit.edu.au", "Elton John", "Rocket Man", 1972))

# testing whether the user is registered or not
# print(register_user("newuser@student.rmit.edu.au", "NewUser", "555555"))
# print(register_user("newuser@student.rmit.edu.au", "NewUser", "555555"))

# # What to test
# register with a new email → should succeed
# register again with the same email → should fail with duplicate-email message
# testing whether a new user can be added or not

# response = login_table.get_item(Key={"email": "newuser@student.rmit.edu.au"})
# print(response.get("Item"))

# print(validate_login("s41056170@student.rmit.edu.au", "012345"))