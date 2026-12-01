from google import genai

client = genai.Client()

result = client.models.embed_content(
    model="gemini-embedding-2", contents="What is the meaning of life?"
)

print(result.embeddings)
