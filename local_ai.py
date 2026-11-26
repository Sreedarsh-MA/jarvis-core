import requests
import json
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def chat_with_local_ai():
    print("\n" + "="*40)
    print("  OFFLINE LOCAL AI ASSISTANT (Llama 3.2)  ")
    print("="*40)
    print("Connected to: localhost:11434")
    print("Type 'quit' or 'exit' to stop the chat.\n")

    url = "http://localhost:11434/api/generate"

    while True:
        user_input = input("You: ")
        
        if user_input.lower() in ['quit', 'exit']:
            print("AI: Goodbye! Staying offline and private.")
            break
        
        # Prepare the payload for Ollama
        payload = {
            "model": "llama3.2",
            "prompt": user_input,
            "stream": False
        }

        try:
            response = requests.post(url, json=payload)
            response.raise_for_status()
            
            # Parse the JSON response
            data = response.json()
            ai_response = data.get("response", "No response received.")
            
            print(f"\nLocal AI: {ai_response}\n")
            
        except requests.exceptions.ConnectionError:
            print("\nError: Could not connect to Ollama. Make sure the Ollama app is running in your system tray!")
        except Exception as e:
            print(f"\nAn error occurred: {e}")

if __name__ == "__main__":
    chat_with_local_ai()
