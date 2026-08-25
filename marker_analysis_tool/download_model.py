import os
import shutil
import sys

# Ensure sentence-transformers is installed
try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    print("Error: sentence-transformers is not installed. Please run 'pip install sentence-transformers'")
    sys.exit(1)

def ensure_model_exists():
    # Define model name and target path
    MODEL_NAME = 'all-MiniLM-L6-v2'
    
    # Get the directory where this script resides (marker_analysis_tool)
    base_dir = os.path.dirname(os.path.abspath(__file__))
    models_dir = os.path.join(base_dir, 'models')
    model_output_path = os.path.join(models_dir, MODEL_NAME)
    
    # Ensure models dir exists
    if not os.path.exists(models_dir):
        os.makedirs(models_dir)
    
    print(f"Target model directory: {model_output_path}")

    if os.path.exists(model_output_path) and os.path.isdir(model_output_path):
         # Check if it has content (naive check)
        if len(os.listdir(model_output_path)) > 0:
            print(f"✅ Model '{MODEL_NAME}' already exists at {model_output_path}")
            return

    print(f"⬇️  Model not found or empty. Downloading '{MODEL_NAME}'...")
    
    try:
        # Download the model
        model = SentenceTransformer(MODEL_NAME)
        
        # Save it to the local directory
        model.save(model_output_path)
        print(f"✅ Successfully saved model to {model_output_path}")
        
    except Exception as e:
        print(f"❌ Failed to download model: {e}")
        # Clean up partial download if necessary
        if os.path.exists(model_output_path):
            shutil.rmtree(model_output_path)
            
if __name__ == "__main__":
    ensure_model_exists()
