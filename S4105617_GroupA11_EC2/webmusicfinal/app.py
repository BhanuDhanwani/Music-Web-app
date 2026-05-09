from flask import Flask, render_template, request, redirect, url_for, session, flash
from db_operations import validate_login, register_user, get_user_subscriptions, query_music, add_subscription, remove_subscription
app = Flask(__name__)

app.secret_key = "music-subscription-secret-key"
def clean_text(value):
    if value is None:
        return ""
    return value.strip()


def clean_email(value):
    if value is None:
        return ""
    return value.strip().lower()

@app.route("/")
def home():
    return redirect(url_for("login"))

@app.route("/login", methods=["GET", "POST"])
def login():
    message = ""

    if request.method == "POST":
        email = clean_email(request.form.get("email"))
        password = clean_text(request.form.get("password"))

        result = validate_login(email, password)

        if result["success"]:
            session["email"] = email
            session["user_name"] = result["user_name"]
            return redirect(url_for("main"))

        else:
            message = result["message"]

    return render_template("login.html", message=message)

@app.route("/register", methods=["GET", "POST"])
def register():
    message = ""

    if request.method == "POST":
        email = clean_email(request.form.get("email"))
        user_name = clean_text(request.form.get("user_name"))
        password = clean_text(request.form.get("password"))

        result = register_user(email, user_name, password)

        if result["success"]:
            flash("Registration successful. Please login.")
            return redirect(url_for("login"))
        else:
            message = result["message"]

    return render_template("register.html", message=message)

@app.route("/main", methods=["GET", "POST"])
def main():
    if "email" not in session:
        return redirect(url_for("login"))

    email = session["email"]
    user_name = session["user_name"]

    subscriptions_result = get_user_subscriptions(email)
    subscriptions = subscriptions_result["items"]

    def song_key(song):
        return (
            song.get("artist", "").strip().lower(),
            song.get("title", "").strip().lower(),
            str(song.get("year", "")).strip()
        )

    subscribed_keys = {song_key(song) for song in subscriptions}

    query_results = []
    query_message = ""

    if request.method == "POST":
        title = clean_text(request.form.get("title"))
        year = clean_text(request.form.get("year"))
        artist = clean_text(request.form.get("artist"))
        album = clean_text(request.form.get("album"))

        if year and not year.isdigit():
            query_message = "Year must be numeric. Please enter a valid year."
            query_results = []
        else:
            result = query_music(
                title=title,
                year=year,
                artist=artist,
                album=album
            )

            query_results = result["items"]

            for song in query_results:
                song["is_subscribed"] = song_key(song) in subscribed_keys

            if result["success"]:
                query_message = f"Number of songs found: {len(query_results)}"
            else:
                query_message = result["message"]

    return render_template(
        "main.html",
        user_name=user_name,
        subscriptions=subscriptions,
        query_results=query_results,
        query_message=query_message
    )

@app.route("/subscribe", methods=["POST"])
def subscribe():
    if "email" not in session:
        return redirect(url_for("login"))

    email = session["email"]

    single_query_song = request.form.get("single_query_song")

    if single_query_song:
        title, artist, year, album, image_key, image_url = single_query_song.split("|||")

        song_item = {
            "title": title,
            "artist": artist,
            "year": year,
            "album": album,
            "image_key": image_key,
            "image_url": image_url
        }

        result = add_subscription(email, song_item)

        if result["success"]:
            flash("Song subscribed successfully.")
        else:
            flash(result["message"])

    return redirect(url_for("main"))

@app.route("/subscribe_selected", methods=["POST"])
def subscribe_selected():
    if "email" not in session:
        return redirect(url_for("login"))

    email = session["email"]

    selected_songs = request.form.getlist("selected_query_songs")

    if not selected_songs:
        flash("Please select at least one song to subscribe.")
        return redirect(url_for("main"))

    success_count = 0
    duplicate_count = 0

    for song_value in selected_songs:
        title, artist, year, album, image_key, image_url = song_value.split("|||")

        song_item = {
            "title": title,
            "artist": artist,
            "year": year,
            "album": album,
            "image_key": image_key,
            "image_url": image_url
        }

        result = add_subscription(email, song_item)

        if result["success"]:
            success_count += 1
        else:
            duplicate_count += 1

    if success_count > 0:
        flash(f"{success_count} song(s) subscribed successfully.")

    if duplicate_count > 0:
        flash(f"{duplicate_count} song(s) already subscribed.")

    return redirect(url_for("main"))

@app.route("/remove", methods=["POST"])
def remove():
    if "email" not in session:
        return redirect(url_for("login"))

    email = session["email"]

    single_song = request.form.get("single_song")

    if single_song:
        artist, title, year = single_song.split("|||")
        remove_subscription(email, artist, title, year)

    return redirect(url_for("main"))

@app.route("/remove_selected", methods=["POST"])
def remove_selected():
    if "email" not in session:
        return redirect(url_for("login"))

    email = session["email"]

    selected_songs = request.form.getlist("selected_songs")

    for song_value in selected_songs:
        artist, title, year = song_value.split("|||")
        remove_subscription(email, artist, title, year)

    return redirect(url_for("main"))

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=80, debug=False)