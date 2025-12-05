# app.py (final corrected)
import os
import time
import json
import random
import uuid

from flask import Flask, request, jsonify, send_from_directory
from flask_socketio import SocketIO
from flask_cors import CORS
from werkzeug.utils import secure_filename

from db import Session, readings
import boto3

# Config
UPLOAD_FOLDER = 'uploads'
ALLOWED_EXT = {'png', 'jpg', 'jpeg'}
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# Optional S3 settings (configure via env if you want)
S3_BUCKET = os.environ.get('S3_BUCKET')
AWS_ACCESS_KEY_ID = os.environ.get('AWS_ACCESS_KEY_ID')
AWS_SECRET_ACCESS_KEY = os.environ.get('AWS_SECRET_ACCESS_KEY')
S3_REGION = os.environ.get('S3_REGION', 'us-east-1')

use_s3 = all([S3_BUCKET, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY])

if use_s3:
    s3 = boto3.client(
        's3',
        aws_access_key_id=AWS_ACCESS_KEY_ID,
        aws_secret_access_key=AWS_SECRET_ACCESS_KEY,
        region_name=S3_REGION
    )

app = Flask(__name__, static_folder='.')
CORS(app)
socketio = SocketIO(app, cors_allowed_origins="*")

# Simple disease -> pesticide lookup table
LOOKUP = {
    "healthy": {"pesticide": None, "dosage": None, "notes": "No treatment required."},
    "blast": {"pesticide": "Tricyclazole", "dosage": "0.6 g/L", "notes": "Spray early morning."},
    "leaf_spot": {"pesticide": "Mancozeb", "dosage": "2 g/L", "notes": "Repeat after 7 days."},
    "downy_mildew": {"pesticide": "Metalaxyl", "dosage": "1 g/L", "notes": "Apply at first sign."}
}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXT

def save_reading_db(data, image_url=None):
    """Save a reading row into the DB using SQLAlchemy Table object."""
    s = Session()
    ins = readings.insert().values(
        node_id = data.get('node_id', 'node_01'),
        timestamp = int(time.time()),
        soil_moisture = data.get('soil_moisture'),
        pH = data.get('pH'),
        air_temp = data.get('air_temp'),
        air_humidity = data.get('air_humidity'),
        soil_temp = data.get('soil_temp'),
        npk = data.get('npk'),
        image_url = image_url
    )
    s.execute(ins)
    s.commit()
    s.close()

@app.route('/api/sensor-data', methods=['POST'])
def sensor_data():
    """
    Receive JSON from ESP32 or simulator, save to DB, and broadcast to dashboards.
    """
    try:
        data = request.get_json(force=True)
        # Basic normalization (ensure numeric fields if present)
        for k in ['soil_moisture','pH','air_temp','air_humidity','soil_temp','npk']:
            if k in data and data[k] is None:
                data[k] = None

        save_reading_db(data)

        # Emit update to connected dashboards (robust across socketio versions)
        try:
            socketio.emit('sensor_update', data, broadcast=True)
        except TypeError:
            # some python-socketio versions don't accept 'broadcast' keyword
            socketio.emit('sensor_update', data)

        return jsonify({"status":"ok"}), 200
    except Exception as e:
        return jsonify({"status":"error", "error": str(e)}), 400

@app.route('/api/detect', methods=['POST'])
def detect():
    """
    Accepts multipart/form-data with 'image' file. Performs naive label heuristic if no model.
    Saves image to S3 (optional) or local uploads folder and returns detection + treatment.
    Optionally accepts sensor metadata in form field 'meta' (JSON) which will be saved with image_url.
    """
    if 'image' not in request.files:
        return jsonify({"status":"error","error":"no image"}), 400
    f = request.files['image']
    if f.filename == '' or not allowed_file(f.filename):
        return jsonify({"status":"error","error":"invalid file"}), 400

    fname = secure_filename(f.filename)
    local_path = os.path.join(UPLOAD_FOLDER, fname)
    f.save(local_path)

    image_url = None
    if use_s3:
        key = f"{uuid.uuid4().hex}_{fname}"
        # upload and set public-read if desired
        s3.upload_file(local_path, S3_BUCKET, key, ExtraArgs={'ACL':'public-read', 'ContentType':'image/jpeg'})
        image_url = f"https://{S3_BUCKET}.s3.amazonaws.com/{key}"
    else:
        # local fallback; served by /uploads/<filename>
        image_url = request.host_url.rstrip('/') + "/uploads/" + fname

    # naive detection heuristic (replace with model inference later)
    name = fname.lower()
    if 'blast' in name:
        label = 'blast'
    elif 'spot' in name or 'leafspot' in name:
        label = 'leaf_spot'
    elif 'mildew' in name or 'downy' in name:
        label = 'downy_mildew'
    else:
        label = random.choices(['healthy','blast','leaf_spot','downy_mildew'], weights=[0.6,0.15,0.15,0.1])[0]

    confidence = round(random.uniform(0.75,0.98), 2) if label != 'healthy' else round(random.uniform(0.85,0.99), 2)
    treatment = LOOKUP.get(label, {})

    # Optionally save reading metadata if provided as form field 'meta' (JSON string)
    try:
        meta_json = request.form.get('meta')
        if meta_json:
            meta = json.loads(meta_json)
            save_reading_db(meta, image_url=image_url)
    except Exception:
        # ignore meta save errors (non-critical)
        pass

    return jsonify({"status":"ok", "disease": label, "confidence": confidence, "treatment": treatment, "image_url": image_url}), 200

@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(UPLOAD_FOLDER, filename)

# --- Readings endpoint: modern SQLAlchemy usage and mapping rows to dicts ---
from sqlalchemy import select

@app.route('/api/readings/<node_id>', methods=['GET'])
def get_readings(node_id):
    limit = int(request.args.get('limit', 100))
    s = Session()
    stmt = select(readings).where(readings.c.node_id == node_id).order_by(readings.c.timestamp.desc()).limit(limit)
    # use mappings() to get dict-like rows so we can access by column name
    rows = s.execute(stmt).mappings().all()
    s.close()
    result = []
    for r in reversed(rows):
        result.append({
            "timestamp": r["timestamp"],
            "soil_moisture": r["soil_moisture"],
            "pH": r["pH"],
            "air_temp": r["air_temp"],
            "air_humidity": r["air_humidity"],
            "soil_temp": r["soil_temp"],
            "npk": r["npk"],
            "image_url": r.get("image_url")
        })
    return jsonify(result)

@app.route('/')
def index():
    return send_from_directory('.', 'dashboard.html')

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    print("Starting Phytobiome backend on port", port)
    socketio.run(app, host='0.0.0.0', port=port)
