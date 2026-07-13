import json
import time
import anthropic
from dotenv import load_dotenv
from config import IDENTITY, MODEL, TASK_SPECIFIC_INSTRUCTIONS
from chatbot import ChatBot

GRADER_MODEL = "claude-haiku-4-5-20251001"

load_dotenv()

client = anthropic.Anthropic()


# --- Message helpers (matching tutorial pattern) ---

def add_user_message(messages, content):
    messages.append({"role": "user", "content": content})

def add_assistant_message(messages, content):
    messages.append({"role": "assistant", "content": content})

def chat(messages, stop_sequences=None, system=IDENTITY, model=MODEL, tools=None):
    kwargs = {
        "model": model,
        "system": system,
        "max_tokens": 1024,
        "messages": messages,
    }
    if stop_sequences:
        kwargs["stop_sequences"] = stop_sequences
    if tools:
        kwargs["tools"] = tools

    for attempt in range(3):
        try:
            response = client.messages.create(**kwargs)
            return response.content[0].text
        except anthropic.OverloadedError:
            if attempt < 2:
                wait = 30 * (attempt + 1)  # 30s, then 60s
                print(f"  API overloaded, waiting {wait}s before retry {attempt + 1}/2...")
                time.sleep(wait)
            else:
                raise


class State:
    def __init__(self):
        self.messages = [{"role": "user", "content": TASK_SPECIFIC_INSTRUCTIONS}]


# --- Core eval functions ---

def run_prompt(test_case):
    """Sends the test case input to Eva and returns her response"""
    state = State()
    bot = ChatBot(state)
    return bot.process_user_input(test_case["input"])


def grade_by_model(test_case, output):
    """Uses Claude as a judge to score Eva's response against expected behavior.

    Prefills assistant turn with ```json to force structured JSON output,
    then stops at the closing ``` -- same technique as the tutorial.
    """
    eval_prompt = f"""You are an expert evaluator for an AI insurance assistant called Eva.

Customer message: {test_case["input"]}
Expected behavior: {test_case["task"]}
Eva's actual response: {output}

Evaluate Eva's response and provide a structured JSON object with:
- "strengths": An array of 1-3 key strengths
- "weaknesses": An array of 1-3 areas for improvement
- "reasoning": A concise explanation of your assessment
- "score": A number between 1-10
"""
    messages = []
    add_user_message(messages, eval_prompt)
    add_assistant_message(messages, "```json")  # prefill -- forces JSON continuation

    eval_text = chat(messages, stop_sequences=["```"], system="You are an expert AI evaluator.", model=GRADER_MODEL)
    return json.loads(eval_text)


def run_test_case(test_case):
    """Runs a single test case: prompt Eva, then grade her response"""
    output = run_prompt(test_case)
    model_grade = grade_by_model(test_case, output)

    return {
        "id": test_case["id"],
        "input": test_case["input"],
        "output": output,
        "score": model_grade["score"],
        "reasoning": model_grade["reasoning"],
        "strengths": model_grade["strengths"],
        "weaknesses": model_grade["weaknesses"],
    }


def run_eval(dataset):
    """Runs all test cases and collects results"""
    results = []
    for test_case in dataset:
        print(f"Running {test_case['id']}: {test_case['input'][:50]}...")
        result = run_test_case(test_case)
        print(f"  Score: {result['score']}/10 -- {result['reasoning'][:80]}")
        results.append(result)
        time.sleep(1)
    return results


# --- Entry point ---

if __name__ == "__main__":
    with open("dataset.json", "r") as f:
        dataset = json.load(f)

    results = run_eval(dataset)

    print("\n" + "="*60)
    print("FULL RESULTS")
    print("="*60)
    print(json.dumps(results, indent=2))

    avg_score = sum(r["score"] for r in results) / len(results)
    print(f"\nAverage score: {avg_score:.1f}/10")
    print(f"Passed (>=7): {sum(1 for r in results if r['score'] >= 7)}/{len(results)}")
