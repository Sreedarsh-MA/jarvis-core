import os
import openai
from dotenv import load_dotenv

# Load secrets from .env (never hardcode keys in source)
load_dotenv()
API_KEY = os.getenv("OPENAI_API_KEY")

client = openai.OpenAI(api_key=API_KEY) if API_KEY else None


def chat_with_ai():
    print("\n" + "=" * 40)
    print("  WELCOME TO YOUR PERSONAL AI ASSISTANT  ")
    print("=" * 40)

    if client is None:
        print("Error: OPENAI_API_KEY is not set. Add it to your .env file.")
        return

    print("Type 'quit' or 'exit' to stop the chat.\n")

    while True:
        user_input = input("You: ")

        if user_input.lower() in ['quit', 'exit']:
            print("AI: Goodbye! Have a great day!")
            break

        try:
            response = client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": "You are a helpful and friendly personal assistant. You are an expert in Python, AI, and Video Editing."},
                    {"role": "user", "content": user_input}
                ]
            )
            ai_response = response.choices[0].message.content
            print(f"\nAI: {ai_response}\n")
        except Exception as e:
            print(f"\nAn error occurred: {e}")


if __name__ == "__main__":
    chat_with_ai()
