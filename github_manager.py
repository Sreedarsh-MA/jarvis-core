import os
from github import Github
from dotenv import load_dotenv

# Load secrets from .env file
load_dotenv()
TOKEN = os.getenv("GITHUB_TOKEN")

def manage_github():
    if not TOKEN or TOKEN == "your_token_here":
        print("Error: Please open the .env file on your desktop and replace 'your_token_here' with your actual GitHub token!")
        return

    try:
        g = Github(TOKEN)
        user = g.get_user()
        print(f"Successfully connected to GitHub as: {user.login}")
        
        # List your repositories
        print("\nYour Repositories:")
        for repo in user.get_repos():
            print(f"- {repo.name}")
            
    except Exception as e:
        print(f"GitHub Error: {e}")

if __name__ == "__main__":
    manage_github()
