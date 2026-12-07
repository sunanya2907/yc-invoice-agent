
import os
import json
from typing import List

from flask import Flask, request, jsonify
from flask_cors import CORS
from dotenv import load_dotenv
from pydantic import BaseModel, Field
from google import genai
from google.genai import types
from supabase import create_client, Client


# ==================================================
# 1. LOAD ENVIRONMENT VARIABLES
# ==================================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")


# ==================================================
# 2. FLASK CONFIGURATION
# ==================================================

app = Flask(__name__)

CORS(
    app,
    resources={
        r"/*": {
            "origins": [
                "http://localhost:3000",
                "http://localhost:5173",
                "https://invoice-agent-ai.netlify.app"
            ]
        }
    }
)

app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024


# ==================================================
# 3. CHECK ENVIRONMENT VARIABLES
# ==================================================

missing_variables = []

if not GEMINI_API_KEY:
    missing_variables.append("GEMINI_API_KEY")

if not SUPABASE_URL:
    missing_variables.append("SUPABASE_URL")

if not SUPABASE_KEY:
    missing_variables.append("SUPABASE_KEY")

if missing_variables:
    raise ValueError(
        "Missing environment variables: "
        + ", ".join(missing_variables)
        + ". Check backend/.env"
    )


# ==================================================
# 4. INITIALIZE GEMINI
# ==================================================

gemini_client = genai.Client(api_key=GEMINI_API_KEY)


# ==================================================
# 5. INITIALIZE SUPABASE
# ==================================================

supabase: Client = create_client(
    SUPABASE_URL,
    SUPABASE_KEY
)


# ==================================================
# 6. PYDANTIC MODELS
# ==================================================

class CatalogItem(BaseModel):
    category: str = ""
    material_specification: str = ""
    indicative_price: str = ""
    unit: str = ""


class CatalogData(BaseModel):
    document_title: str = ""
    catalog_date: str = ""
    primary_reference_market: str = ""
    items: List[CatalogItem] = Field(default_factory=list)


# ==================================================
# 7. HOME ROUTE
# ==================================================

@app.route("/", methods=["GET"])
def home():
    return jsonify({
        "success": True,
        "message": "Invoice Agent AI backend is running"
    })


# ==================================================
# 8. HEALTH CHECK
# ==================================================

@app.route("/health", methods=["GET"])
def health():
    return jsonify({
        "success": True,
        "message": "Invoice Agent AI backend is running"
    })


# ==================================================
# 9. SUPABASE CONNECTION TEST
# ==================================================

@app.route("/test-supabase", methods=["GET"])
def test_supabase():

    try:
        response = (
            supabase
            .table("catalog_items")
            .select("id")
            .limit(1)
            .execute()
        )

        return jsonify({
            "success": True,
            "message": "Supabase connected successfully",
            "records_found": len(response.data)
        })

    except Exception as e:

        error_message = str(e)

        print("\n========== SUPABASE ERROR ==========")
        print(repr(e))
        print("====================================\n")

        return jsonify({
            "success": False,
            "error": error_message
        }), 500


# ==================================================
# 10. PDF UPLOAD AND GEMINI EXTRACTION
# ==================================================

@app.route("/upload", methods=["POST"])
def upload_pdf():

    try:

        if "file" not in request.files:
            return jsonify({
                "success": False,
                "error": "No PDF file was provided"
            }), 400

        file = request.files["file"]

        if not file.filename:
            return jsonify({
                "success": False,
                "error": "Please select a PDF file"
            }), 400

        if not file.filename.lower().endswith(".pdf"):
            return jsonify({
                "success": False,
                "error": "Only PDF files are supported"
            }), 400

        pdf_data = file.read()

        if not pdf_data:
            return jsonify({
                "success": False,
                "error": "The uploaded PDF is empty"
            }), 400

        prompt = """
        Extract catalog information from the uploaded PDF.

        Return:
        1. Document title
        2. Catalog date
        3. Primary reference market
        4. All catalog items with:
           - category
           - material specification
           - indicative price
           - unit

        Do not invent missing information.
        Use empty strings when information is unavailable.
        """

        response = gemini_client.models.generate_content(
            model="gemini-3.8-flash",
            contents=[
                types.Part.from_bytes(
                    data=pdf_data,
                    mime_type="application/pdf"
                ),
                prompt
            ],
            config={
                "response_mime_type": "application/json",
                "response_schema": CatalogData
            }
        )

        if not response.text:
            return jsonify({
                "success": False,
                "error": "Gemini returned an empty response"
            }), 500

        extracted_data = json.loads(response.text)

        return jsonify({
            "success": True,
            "message": "PDF processed successfully",
            "data": extracted_data
        })

    except Exception as e:

        print("PDF EXTRACTION ERROR:", repr(e))

        return jsonify({
            "success": False,
            "error": "PDF processing failed. Check the backend terminal."
        }), 500


# ==================================================
# 11. SAVE DATA TO SUPABASE
# ==================================================

@app.route("/sync", methods=["POST"])
def sync_data():

    try:

        body = request.get_json(silent=True) or {}
        data = body.get("data", body)

        if not isinstance(data, dict):
            return jsonify({
                "success": False,
                "error": "Invalid data format"
            }), 400

        catalog = CatalogData.model_validate(data)

        if not catalog.items:
            return jsonify({
                "success": False,
                "error": "No catalog items found to save"
            }), 400

        rows = []

        for item in catalog.items:

            rows.append({
                "document_title": catalog.document_title,
                "catalog_date": catalog.catalog_date,
                "primary_reference_market": catalog.primary_reference_market,
                "category": item.category,
                "material_specification": item.material_specification,
                "indicative_price": item.indicative_price,
                "unit": item.unit
            })

        result = (
            supabase
            .table("catalog_items")
            .insert(rows)
            .execute()
        )

        return jsonify({
            "success": True,
            "message": "Data saved successfully to Supabase",
            "records_saved": len(rows),
            "data": result.data
        })

    except Exception as e:

        print("\n========== SUPABASE SAVE ERROR ==========")
        print(repr(e))
        print("=========================================\n")

        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


# ==================================================
# 12. APPLICATION START
# ==================================================

if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", 5000)),
        debug=False
    )
