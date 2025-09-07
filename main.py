import asyncio
import json
import os
import httpx
import google.generativeai as genai
from dotenv import load_dotenv

# Load environment variables from a .env file
load_dotenv()

# --- Configuration ---
GITHUB_SERVER_URL = "https://api.githubcopilot.com/mcp/"

# --- Main Application Class ---
class MCP_Assistant:
    def __init__(self):
        self.message_id_counter = 1
        self.master_tool_catalog = {}
        
        # Configure Gemini Client
        gemini_api_key = os.getenv("GEMINI_API_KEY")
        if not gemini_api_key:
            raise ValueError("GEMINI_API_KEY not found in .env or environment.")
        genai.configure(api_key=gemini_api_key)
        self.gemini_model = genai.GenerativeModel('gemini-1.5-flash-latest')
        
        # Configure GitHub Authentication
        self.github_pat = os.getenv("GITHUB_PAT")
        if not self.github_pat:
            raise ValueError("GITHUB_PAT not found in .env or environment.")
            
        self.headers = {
            "Authorization": f"Bearer {self.github_pat}",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "MyMCPTutorialClient/1.0"
        }
        self.http_client = httpx.AsyncClient(headers=self.headers, timeout=60.0)

    async def close_session(self):
        await self.http_client.aclose()

    async def _send_mcp_request(self, payload):
        print(f"DEBUG: Sending MCP request: {payload}")
        try:
            response = await self.http_client.post(GITHUB_SERVER_URL, json=payload)
            response.raise_for_status()
            return response
        except httpx.RequestError as e:
            raise RuntimeError(f"MCP network request failed: {e}")
        except httpx.HTTPStatusError as e:
            raise RuntimeError(f"MCP server HTTP error: {e.response.status_code} - {e.response.text}")

    async def initialize_session(self):
        print("--- 1. Initializing Session ---")
        req = {"jsonrpc": "2.0", "id": self.message_id_counter, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "clientInfo": {"name": "MyClient", "version": "1.0"}}}
        self.message_id_counter += 1
        response = await self._send_mcp_request(req)
        session_id = response.headers.get("mcp-session-id")
        if not session_id:
            raise RuntimeError("MCP initialization failed: No session ID.")
        self.http_client.headers["mcp-session-id"] = session_id
        print(f"--- Session Initialized: {session_id} ---")

    async def discover_tools(self):
        print("\n--- 2. Discovering Tools ---")
        req = {"jsonrpc": "2.0", "id": self.message_id_counter, "method": "tools/list"}
        self.message_id_counter += 1
        response = await self._send_mcp_request(req)
        data = response.json()
        if 'tools' in data.get('result', {}):
            self.master_tool_catalog = {tool['name']: tool for tool in data['result']['tools']}
            print(f"--- Tool Discovery Complete! Found {len(self.master_tool_catalog)} tools. ---")
        else:
            raise RuntimeError("Tool discovery failed.")

    def _format_tools_for_gemini(self):
        tools = []
        for name, details in self.master_tool_catalog.items():
            schema = details.get('inputSchema', {})
            properties = schema.get('properties', {})
            gemini_properties = {}
            for prop_name, prop_details in properties.items():
                mcp_type = prop_details.get("type", "string")
                prop = {"type": "STRING"}
                if mcp_type in ["number", "integer"]:
                    prop["type"] = "NUMBER"
                elif mcp_type == "boolean":
                    prop["type"] = "BOOLEAN"
                if "enum" in prop_details:
                    prop["enum"] = prop_details["enum"]
                gemini_properties[prop_name] = prop
            tools.append({"name": name, "description": details["description"], "parameters": {"type": "OBJECT", "properties": gemini_properties}})
        return tools

    async def execute_single_turn(self, user_prompt):
        print(f"\n--- 3. Executing Single Turn for Prompt: '{user_prompt}' ---")
        
        tools_for_gemini = self._format_tools_for_gemini()
        response = self.gemini_model.generate_content(user_prompt, tools=tools_for_gemini)
        
        # Check if the model decided to call a tool
        try:
            function_call = response.candidates[0].content.parts[0].function_call
        except (AttributeError, IndexError):
            function_call = None

        if function_call and function_call.name:
            print(f"\n--- Gemini DECISION: Call tool '{function_call.name}' ---")
            tool_name = function_call.name
            tool_args = {key: value for key, value in function_call.args.items()}
            
            call_request = {"jsonrpc": "2.0", "id": self.message_id_counter, "method": "tools/call", "params": {"name": tool_name, "arguments": tool_args}}
            self.message_id_counter += 1
            
            tool_response = await self._send_mcp_request(call_request)
            print(f"\n--- FINAL RESULT (from Tool) ---\n{json.dumps(tool_response.json(), indent=2)}\n--------------------")
        else:
            # The model responded with text directly
            print(f"\n--- FINAL RESULT (Direct Answer) ---\n{response.text}\n--------------------")


# --- Main Execution Block ---
async def main():
    assistant = MCP_Assistant()
    try:
        await assistant.initialize_session()
        await assistant.discover_tools()
        # You can change this prompt to test different tools
        prompt = "how many repositories do I own on github?"
        await assistant.execute_single_turn(prompt)
    except Exception as e:
        print(f"ERROR: An unhandled exception occurred in main: {e}")
    finally:
        await assistant.close_session()
        print("\n--- Session Closed ---")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except RuntimeError as e:
        if "cannot be called from a running event loop" in str(e):
            import nest_asyncio
            nest_asyncio.apply()
            asyncio.run(main())
        else:
            raise
