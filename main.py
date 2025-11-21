import os
import sys
import json
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from tkinter.scrolledtext import ScrolledText
import google.generativeai as genai
import time
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed

# -------------------- Config --------------------
GEMINI_MODEL = "gemini-2.5-flash"

# -------------------- Helper Functions --------------------
def ensure_dir(path):
    if not os.path.exists(path):
        os.makedirs(path)
    return path

def ensure_dir(path):
    if not os.path.exists(path):
        os.makedirs(path)
    return path

# -------------------- SRT Parser --------------------
def parse_srt(content):
    """Parses SRT content into a list of blocks."""
    content = content.replace('\r\n', '\n').replace('\r', '\n')
    blocks = content.strip().split('\n\n')
    parsed_blocks = []
    for block in blocks:
        lines = block.strip().split('\n')
        if len(lines) >= 3:
            index = lines[0]
            timestamp = lines[1]
            text = "\n".join(lines[2:])
            parsed_blocks.append({"index": index, "timestamp": timestamp, "text": text})
    return parsed_blocks

def build_srt(blocks):
    """Reconstructs SRT content from blocks."""
    output = []
    for block in blocks:
        output.append(f"{block['index']}\n{block['timestamp']}\n{block['text']}")
    return "\n\n".join(output)

# -------------------- App --------------------
class SubtitleTranslatorApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Subtitle Translator (Gemini - Parallel)")
        self.geometry("750x800")
        self.minsize(600, 600)
        self.configure(bg="#f5f6f5")

        # Startup Checks
        if getattr(sys, 'frozen', False):
            base_dir = os.path.dirname(sys.executable)
        else:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            
        self.output_dir = ensure_dir(os.path.join(base_dir, "output"))
        self.tmp_dir = ensure_dir(os.path.join(base_dir, "tmp"))
        
        key_file = os.path.join(base_dir, "key.txt")
        glossary_file = os.path.join(base_dir, "glossary.txt")

        if not os.path.exists(key_file):
            with open(key_file, "w", encoding="utf-8") as f:
                f.write("") # Create empty file
            messagebox.showwarning("Setup Required", f"Created key.txt at {base_dir}.\nPlease add your Gemini API keys to it (one per line) and restart the application.")
            self.destroy()
            return

        # Load Keys
        self.gemini_api_keys = self.load_keys(key_file)
        if not self.gemini_api_keys:
            messagebox.showerror("Error", f"No keys found in {key_file}.\nPlease add your Gemini API keys and restart.")
            self.destroy()
            return

        self.key_timestamps = {key: 0 for key in self.gemini_api_keys} 
        self.key_lock = threading.Lock()
        
        # Load Glossary
        self.glossary = self.load_glossary(glossary_file)
        
        # Internal Configuration
        self.trans_config = {
            "output_language": "Vietnamese",
            "chunk_size": 22,
            "languages": {
                "Vietnamese": "vn",
                "English": "en",
                "Korean": "kr",
                "Japanese": "jp",
                "Chinese": "cn"
            }
        }
        self.languages = self.trans_config["languages"]
        
        default_lang = self.trans_config["output_language"]
        self.output_lang_var = tk.StringVar(value=default_lang)
        self.file_paths = []
        self.status_var = tk.StringVar(value="Ready.")
        self.progress_var = tk.DoubleVar(value=0.0)
        self.is_processing = False

        self._build_ui()

    def load_keys(self, file_path):
        keys = []
        if os.path.exists(file_path):
            with open(file_path, "r", encoding="utf-8") as f:
                for line in f:
                    key = line.strip()
                    if key:
                        keys.append(key)
        return keys

    def load_glossary(self, file_path):
        glossary = {}
        if os.path.exists(file_path):
            with open(file_path, "r", encoding="utf-8") as f:
                for line in f:
                    if "=" in line and not line.strip().startswith("#"):
                        parts = line.split("=", 1)
                        glossary[parts[0].strip()] = parts[1].strip()
        return glossary

    def _build_ui(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TLabel", background="#f5f6f5", font=("Helvetica", 11))
        style.configure("TButton", font=("Helvetica", 10), padding=6)
        style.configure("TFrame", background="#f5f6f5")
        style.configure("Accent.TButton", font=("Helvetica", 10, "bold"), background="#4a90e2", foreground="white")

        # Main Container
        main_frame = ttk.Frame(self, padding=20)
        main_frame.pack(fill=tk.BOTH, expand=True)

        # File Selection
        file_frame = ttk.LabelFrame(main_frame, text="Input Files", padding=10)
        file_frame.pack(fill=tk.X, pady=(0, 15))
        
        self.file_list_label = ttk.Label(file_frame, text="No files selected", wraplength=500)
        self.file_list_label.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))
        ttk.Button(file_frame, text="Browse...", command=self.browse_files).pack(side=tk.RIGHT)

        # Settings
        settings_frame = ttk.LabelFrame(main_frame, text="Settings", padding=10)
        settings_frame.pack(fill=tk.X, pady=(0, 15))

        ttk.Label(settings_frame, text="Target Language:").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=5)
        
        lang_cb = ttk.Combobox(settings_frame, textvariable=self.output_lang_var, values=list(self.languages.keys()), state="readonly")
        lang_cb.grid(row=0, column=1, sticky="ew", pady=5)
        
        settings_frame.columnconfigure(1, weight=1)

        # Actions
        action_frame = ttk.Frame(main_frame)
        action_frame.pack(fill=tk.X, pady=(0, 15))
        
        self.translate_btn = ttk.Button(action_frame, text="Start Translation", style="Accent.TButton", command=self.start_translation)
        self.translate_btn.pack(fill=tk.X, ipady=5)

        # Progress Bar
        self.progress_bar = ttk.Progressbar(main_frame, variable=self.progress_var, maximum=100)
        self.progress_bar.pack(fill=tk.X, pady=(0, 10))

        # Log Area
        log_frame = ttk.LabelFrame(main_frame, text="Logs", padding=10)
        log_frame.pack(fill=tk.BOTH, expand=True)
        
        self.log_area = ScrolledText(log_frame, height=10, state="disabled", font=("Consolas", 9))
        self.log_area.pack(fill=tk.BOTH, expand=True)

        # Status Bar
        status_bar = ttk.Label(self, textvariable=self.status_var, relief="sunken", anchor="w", padding=(10, 5))
        status_bar.pack(side=tk.BOTTOM, fill=tk.X)

    def log(self, message):
        self.log_area.config(state="normal")
        self.log_area.insert(tk.END, message + "\n")
        self.log_area.see(tk.END)
        self.log_area.config(state="disabled")

    def browse_files(self):
        filenames = filedialog.askopenfilenames(filetypes=[("SRT Files", "*.srt"), ("All Files", "*.*")])
        if filenames:
            self.file_paths = filenames
            count = len(filenames)
            self.file_list_label.config(text=f"{count} file(s) selected")
            self.log(f"Selected {count} files.")

    def start_translation(self):
        if self.is_processing:
            # Stop action
            self.is_processing = False
            self.translate_btn.config(text="Stopping...", state="disabled")
            self.status_var.set("Stopping...")
            return

        # Start action
        if not self.file_paths:
            messagebox.showwarning("Warning", "Please select at least one SRT file.")
            return
        
        target_lang_name = self.output_lang_var.get()
        if not target_lang_name:
            messagebox.showwarning("Warning", "Please select a target language.")
            return

        # Reload Glossary
        self.glossary = self.load_glossary("glossary.txt")

        # Update config
        self.trans_config["output_language"] = target_lang_name
        
        self.is_processing = True
        self.translate_btn.config(state="disabled") # Disable immediately
        self.log(f"Starting translation for {len(self.file_paths)} files to {target_lang_name}...")
        
        # Schedule button change to "Stop" after 2 seconds
        self.after(2000, self._enable_stop_button)
        
        thread = threading.Thread(target=self._process_all_files, args=(target_lang_name,), daemon=True)
        thread.start()

    def _enable_stop_button(self):
        if self.is_processing:
            self.translate_btn.config(text="Stop Translation", state="normal")

    def _process_all_files(self, target_lang_name):
        lang_code = self.languages.get(target_lang_name, "vn")
        
        total_files = len(self.file_paths)
        for idx, file_path in enumerate(self.file_paths):
            if not self.is_processing: break
            
            self.log(f"Processing file {idx+1}/{total_files}: {os.path.basename(file_path)}")
            self._process_single_file(file_path, target_lang_name, lang_code, self.output_dir, self.tmp_dir)
        
        # Reset UI
        self.is_processing = False
        self.after(0, self._reset_ui_state)

    def _reset_ui_state(self):
        self.translate_btn.config(text="Start Translation", state="normal")
        self.status_var.set("All tasks completed." if self.progress_var.get() >= 100 else "Stopped.")
        if self.progress_var.get() >= 100:
             messagebox.showinfo("Done", "All files processed.")

    def _process_single_file(self, file_path, target_lang_name, lang_code, output_dir, tmp_dir):
        try:
            # Read file with encoding detection
            content = ""
            encodings_to_try = ["utf-8", "utf-8-sig", "utf-16", "cp1252", "latin-1"]
            
            for encoding in encodings_to_try:
                try:
                    with open(file_path, "r", encoding=encoding) as f:
                        content = f.read()
                    self.log(f"  - Successfully read file using {encoding} encoding.")
                    break
                except UnicodeDecodeError:
                    continue
            
            if not content:
                raise Exception("Could not decode file with common encodings.")
            
            blocks = parse_srt(content)
            total_blocks = len(blocks)
            self.log(f"  - Loaded {total_blocks} blocks.")

            chunk_size = self.trans_config.get("chunk_size", 22)
            base_name = os.path.splitext(os.path.basename(file_path))[0]
            
            # Prepare chunks
            chunks = []
            for i in range(0, total_blocks, chunk_size):
                chunk_data = blocks[i:i+chunk_size]
                
                # Context: Get last line of previous chunk
                context = ""
                if i > 0:
                    prev_block = blocks[i-1]
                    context = prev_block["text"].replace("\n", " ")

                chunks.append({
                    "index": i // chunk_size,
                    "start_idx": i,
                    "data": chunk_data,
                    "context": context
                })
            
            self.log(f"  - Split into {len(chunks)} chunks. Starting parallel translation...")
            self.progress_var.set(0)
            
            # Parallel Processing
            translated_chunks = {}
            # User requested max 3 threads
            max_workers = 3
            
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(self._process_chunk_task, chunk, target_lang_name, base_name, tmp_dir): chunk["index"]
                    for chunk in chunks
                }
                
                completed_count = 0
                for future in as_completed(futures):
                    if not self.is_processing:
                        executor.shutdown(wait=False)
                        return

                    chunk_idx = futures[future]
                    try:
                        result_blocks = future.result()
                        translated_chunks[chunk_idx] = result_blocks
                        completed_count += 1
                        
                        # Update progress bar
                        progress = (completed_count / len(chunks)) * 100
                        self.progress_var.set(progress)
                        self.status_var.set(f"Translating {base_name}: {completed_count}/{len(chunks)} chunks")
                        
                    except Exception as e:
                        self.log(f"    - Chunk {chunk_idx} failed: {e}")
            
            # Merge
            self.log(f"  - Merging...")
            final_blocks = []
            for i in range(len(chunks)):
                if i in translated_chunks:
                    final_blocks.extend(translated_chunks[i])
                else:
                    self.log(f"    - Warning: Chunk {i} missing from results. Using original.")
                    final_blocks.extend(chunks[i]["data"])

            # Save final file
            output_filename = f"{lang_code}_{base_name}.srt"
            output_path = os.path.join(output_dir, output_filename)
            
            final_content = build_srt(final_blocks)
            with open(output_path, "w", encoding="utf-8") as f:
                f.write(final_content)
            
            self.log(f"  - Saved final translation to: {output_filename}")

            # Cleanup Temp Files
            try:
                for i in range(len(chunks)):
                    temp_filename = f"{base_name}_part_{i}.srt"
                    temp_path = os.path.join(tmp_dir, temp_filename)
                    if os.path.exists(temp_path):
                        os.remove(temp_path)
                self.log(f"  - Cleaned up temporary files.")
            except Exception as e:
                self.log(f"  - Warning: Could not clean up some temp files: {e}")

        except Exception as e:
            self.log(f"  - Error processing file: {e}")
            import traceback
            traceback.print_exc()

    def _process_chunk_task(self, chunk_info, target_lang, base_name, tmp_dir):
        chunk_data = chunk_info["data"]
        chunk_idx = chunk_info["index"]
        context = chunk_info["context"]
        
        temp_filename = f"{base_name}_part_{chunk_idx}.srt"
        temp_path = os.path.join(tmp_dir, temp_filename)
        
        # Prepare JSON input
        input_texts = [b["text"] for b in chunk_data]
        
        translated_texts = self._translate_list_with_retry(input_texts, target_lang, context)
        
        # Fallback
        if not translated_texts or len(translated_texts) != len(input_texts):
            translated_texts = []
            for text in input_texts:
                res = self._translate_text_simple(text, target_lang)
                translated_texts.append(res if res else text)
        
        # Reconstruct blocks & Post-process
        result_blocks = []
        for j, block in enumerate(chunk_data):
            raw_text = translated_texts[j] if j < len(translated_texts) else block["text"]
            clean_text = self._post_process_text(raw_text)
            
            result_blocks.append({
                "index": block["index"],
                "timestamp": block["timestamp"],
                "text": clean_text
            })
        
        # Save temp
        with open(temp_path, "w", encoding="utf-8") as f:
            f.write(build_srt(result_blocks))
        
        # Wait 2s before next chunk in this thread
        time.sleep(2)
            
        return result_blocks

    def _post_process_text(self, text):
        # 1. Remove surrounding quotes
        text = text.strip()
        if text.startswith('"') and text.endswith('"'):
            text = text[1:-1]
        if text.startswith("'") and text.endswith("'"):
            text = text[1:-1]
        
        # 2. Fix spacing around punctuation (optional, simple ones)
        text = text.replace(" ,", ",").replace(" .", ".")
        
        return text.strip()

    def _translate_list_with_retry(self, text_list, lang, context=""):
        glossary_text = ""
        if self.glossary:
            glossary_text = "Use these terms exactly:\n" + "\n".join([f"{k} -> {v}" for k, v in self.glossary.items()])

        prompt = f"""You are a professional subtitle translator. Translate the following list of subtitle lines to {lang}.
Please translate this section into common language, not transcription.
Return ONLY a valid JSON array of strings.
Maintain the exact number of items.

Context (Previous line): "{context}"

{glossary_text}

IMPORTANT: Preserve proper nouns, names, and places.
Input:
{json.dumps(text_list, ensure_ascii=False)}
"""
        return self._call_gemini_with_retry(prompt, is_json=True)

    def _translate_text_simple(self, text, lang):
        prompt = f"""Translate this subtitle to {lang}. Preserve proper nouns. Return only the translation.
Input: {text}"""
        return self._call_gemini_with_retry(prompt, is_json=False)

    def _call_gemini_with_retry(self, prompt, is_json):
        max_retries = 120
        
        for attempt in range(max_retries + 1):
            # Get a key
            api_key = self._get_available_key()
            
            try:
                genai.configure(api_key=api_key)
                model = genai.GenerativeModel(GEMINI_MODEL)
                response = model.generate_content(prompt)
                result = response.text.strip()
                
                if is_json:
                    # Clean up markdown code blocks if present
                    if result.startswith("```"):
                        result = result.strip("`").replace("json\n", "").replace("json", "")
                    try:
                        parsed = json.loads(result)
                        if isinstance(parsed, list):
                            return parsed
                    except:
                        pass # Failed to parse
                else:
                    if result: return result
                    
            except Exception as e:
                self.log(f"    - API Error (Attempt {attempt+1}/{max_retries+1}): {e}")
                error_str = str(e).lower()
                if "429" in error_str or "quota" in error_str or "resource exhausted" in error_str:
                    self.log("    - Quota exceeded. Waiting 30s...")
                    time.sleep(30)
                    continue # Skip the standard 2s wait
            
            # If we are here, it failed. Wait a bit before retry loop
            time.sleep(2)
        
        return None

    def _get_available_key(self):
        # Simple round-robin or random with cooldown check
        # Since we are in threads, we need to be careful.
        # We will loop until we find a key that is ready.
        
        while True:
            with self.key_lock:
                now = time.time()
                # Find a key that is ready (last_used + 2s < now)
                # To ensure fair usage, we can sort by last_used
                sorted_keys = sorted(self.gemini_api_keys, key=lambda k: self.key_timestamps[k])
                
                best_key = sorted_keys[0]
                last_used = self.key_timestamps[best_key]
                
                if now - last_used >= 2.0:
                    self.key_timestamps[best_key] = now
                    return best_key
                else:
                    wait_time = 2.0 - (now - last_used)
            
            # If no key is ready, wait for the best candidate's remaining time
            time.sleep(max(0.1, wait_time))

if __name__ == "__main__":
    app = SubtitleTranslatorApp()
    app.mainloop()
