import os
from github import Github
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv("GITHUB_TOKEN")

def study_repo():
    try:
        g = Github(TOKEN)
        user = g.get_user()
        # Studying the main public repo found earlier
        repo = user.get_repo("sreedarshma58.github.io")
        
        print(f"Studying Repository: {repo.full_name}")
        print("-" * 30)
        
        # Get all files in the root
        contents = repo.get_contents("")
        for content_file in contents:
            print(f"Found file: {content_file.path}")
            if content_file.name.endswith((".py", ".html", ".css", ".js", ".md")):
                # Read the content of the file
                text = content_file.decoded_content.decode("utf-8")
                print(f"--- Content of {content_file.name} ---")
                print(text[:500] + "..." if len(text) > 500 else text)
                print("-" * 30)
                
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    study_repo()
