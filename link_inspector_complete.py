"""
STIP Survey Link Inspector
"""
import pandas as pd
import requests
import time
import os
import re
import hashlib
from urllib.parse import urlparse, unquote, urljoin
from bs4 import BeautifulSoup
from typing import Tuple, List, Optional
from playwright.sync_api import sync_playwright
import warnings

warnings.filterwarnings('ignore')

# Configuration
CHROMIUM_PATH = None  # set to your local Chromium/Chrome path if needed
FILE_LINK = None
DELAY_BETWEEN_REQUESTS = 1.0
REQUEST_TIMEOUT = 15
PDF_TIMEOUT = 30
OUTPUT_DIR = None

# File extensions to detect and download
# Note: Images (.jpg, .png, .gif) and web pages (.html, .htm) are excluded
# Add them here if you want to capture those file types
FILE_EXTENSIONS = [
    '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx', 
    '.pdf', '.odt', '.ods', '.odp', '.hwp', '.hwpx', 
    '.zip', '.rar', '.7z', '.json', '.csv', 
    '.rtf', '.txt', '.jpg', '.jpeg', '.png'
]

# Content-Type patterns that indicate downloadable files
DOWNLOADABLE_CONTENT_TYPES = ['pdf', 'msword', 'vnd.ms-', 'vnd.openxmlformats', 'zip', 'hancom']



class LinkInspector:
    def __init__(self, output_dir: str, chromium_path: Optional[str] = None):
        self.output_dir = output_dir
        self.chromium_path = chromium_path
        self.session = requests.Session()
        self.session.headers.update({'User-Agent': 'Mozilla/5.0'})
        os.makedirs(output_dir, exist_ok=True)
        self.playwright = None
        self.browser = None
        
        # Cache to prevent duplicate downloads within same InternetLink
        # Structure: {link_num: {url_hash: file_num}}
        self.download_cache = {}
        
        print(f"✓ Output directory: {output_dir}/")
    
    def _get_url_hash(self, url: str) -> str:
        """Generate a consistent hash for URL (for cache keys)"""
        # Normalize URL: remove trailing slashes, lowercase domain
        normalized = url.lower().rstrip('/')
        return hashlib.md5(normalized.encode()).hexdigest()[:16]
    
    def _is_already_downloaded(self, url: str, link_num: int) -> Optional[int]:
        """Check if URL was already downloaded for this link_num.
        Returns file_num if found, None otherwise."""
        url_hash = self._get_url_hash(url)
        if link_num in self.download_cache:
            return self.download_cache[link_num].get(url_hash)
        return None
    
    def _mark_as_downloaded(self, url: str, link_num: int, file_num: int):
        """Mark URL as downloaded for this link_num"""
        url_hash = self._get_url_hash(url)
        if link_num not in self.download_cache:
            self.download_cache[link_num] = {}
        self.download_cache[link_num][url_hash] = file_num
    
    def _clear_cache_for_link(self, link_num: int):
        """Clear cache for a specific link (called when starting new link)"""
        if link_num in self.download_cache:
            del self.download_cache[link_num]
    
    def start_browser(self):
        if self.browser is None:
            try:
                self.playwright = sync_playwright().start()
                launch_options = {'headless': True}
                if self.chromium_path:
                    launch_options['executable_path'] = self.chromium_path
                self.browser = self.playwright.chromium.launch(**launch_options)
                print("✓ Browser started")
            except Exception as e:
                print(f"⚠ Browser error: {e}")
                self.browser = None
    
    def stop_browser(self):
        if self.browser:
            self.browser.close()
        if self.playwright:
            self.playwright.stop()
    
    def clear_cache_for_link(self, link_num: int):
        """Clear download cache for a specific InternetLink (called at start of each link)"""
        self.download_cache[link_num] = {}
    
    def get_url_hash(self, url: str) -> str:
        """Generate a hash for URL deduplication"""
        # Normalize URL: remove trailing slashes, lowercase, strip whitespace
        normalized = url.strip().rstrip('/').lower()
        return hashlib.md5(normalized.encode()).hexdigest()[:12]
    
    def is_already_downloaded(self, url: str, link_num: int) -> Optional[int]:
        """Check if URL was already downloaded for this InternetLink.
        Returns the file_num if found, None otherwise."""
        if link_num not in self.download_cache:
            return None
        
        url_hash = self.get_url_hash(url)
        return self.download_cache[link_num].get(url_hash)
    
    def mark_as_downloaded(self, url: str, link_num: int, file_num: int):
        """Mark a URL as downloaded for this InternetLink"""
        if link_num not in self.download_cache:
            self.download_cache[link_num] = {}
        
        url_hash = self.get_url_hash(url)
        self.download_cache[link_num][url_hash] = file_num
    
    def is_file_url(self, url: str) -> bool:
        """Check if URL points to a downloadable file"""
        return self.get_file_extension(url) != '.bin'
    
    def is_generic_homepage(self, url: str) -> bool:
        return urlparse(url).path.rstrip('/') in ('', '/')
    
    def get_extension_from_content_type(self, content_type: str) -> str:
        """Map Content-Type to file extension"""
        ct_lower = content_type.lower()
        
        # Common mappings
        mappings = {
            'pdf': '.pdf',
            'msword': '.doc',
            'vnd.openxmlformats-officedocument.wordprocessingml': '.docx',
            'vnd.ms-excel': '.xls',
            'vnd.openxmlformats-officedocument.spreadsheetml': '.xlsx',
            'vnd.ms-powerpoint': '.ppt',
            'vnd.openxmlformats-officedocument.presentationml': '.pptx',
            'vnd.hancom.hwp': '.hwp',
            'zip': '.zip',
            'x-zip': '.zip',
            'rar': '.rar',
            'x-rar': '.rar',
            '7z': '.7z',
            'x-7z': '.7z',
            'plain': '.txt',
            'csv': '.csv',
            'json': '.json',
            'jpg' : '.jpg',
            'jpeg' : '.jpeg',
            'png' : '.png'
        }
        
        for key, ext in mappings.items():
            if key in ct_lower:
                return ext
        
        return ''
    
    def extract_download_links(self, html: str, base_url: str, use_browser_fallback: bool = True) -> List[Tuple[str, str]]:
        """Extract download links and their suggested filenames from HTML.
        Returns list of (url, suggested_filename) tuples.
        If no links found and browser available, tries JavaScript rendering.
        """
        links = []
        try:
            soup = BeautifulSoup(html, 'html.parser')
            
            # Search in <main> or <body> first, fallback to entire document
            search_section = soup.find('main') or soup.find('body') or soup
            
            for link in search_section.find_all('a'):
                is_download = False
                url = None
                suggested_filename = None
                
                # Get URL from href attribute
                if link.get('href'):
                    url = urljoin(base_url, link['href'])
                    url_lower = url.lower()
                    path = url_lower.split('?')[0].split('#')[0]
                    
                    # Check if extension appears in URL path
                    if any(ext in path for ext in FILE_EXTENSIONS):
                        is_download = True
                    # Check for download script patterns
                    elif any(pattern in path for pattern in ['/download.', '/file.', '/attach.', '/document.', '/getfile']):
                        if any(param in url_lower for param in ['fileid=', 'docid=', 'bkey=', 'file=', 'doc=', 'id=', 'key=']):
                            is_download = True
                    
                    # Check link text/attributes for file indicators
                    if not is_download:
                        link_text = link.get_text().lower()
                        link_title = (link.get('title') or '').lower()
                        link_class = ' '.join(link.get('class', [])).lower()
                        
                        # Extract extension keywords from FILE_EXTENSIONS (e.g., '.pdf' -> 'pdf')
                        file_indicators = [ext.lstrip('.') for ext in FILE_EXTENSIONS]
                        file_indicators.extend(['download', 'attach', 'file'])
                        
                        if any(indicator in link_text or indicator in link_title or indicator in link_class 
                               for indicator in file_indicators):
                            if any(pattern in url_lower for pattern in ['download', 'file', 'attach', 
                                'document', 'getfile', '.do?', '.jsp?', '.asp?', '.php?', '.action?']):
                                is_download = True
                    
                    # Extract filename from title attribute if it looks like a filename
                    if is_download:
                        title = link.get('title', '').strip()
                        if title and any(ext in title.lower() for ext in FILE_EXTENSIONS):
                            # Title contains filename with extension
                            suggested_filename = title
                
                # Check onclick attribute for JavaScript download handlers
                onclick = link.get('onclick', '')
                if onclick:
                    onclick_urls = re.findall(r'["\']([^"\']+\.(?:do|jsp|asp|php|action)[^"\']*)["\']', onclick)
                    if not onclick_urls:
                        onclick_urls = re.findall(r'["\']([^"\']*[/]?[^/]+\.(?:pdf|hwp|doc|docx|xls|xlsx|ppt|pptx|zip|rar)[^"\']*)["\']', onclick, re.IGNORECASE)
                    
                    for onclick_url in onclick_urls:
                        full_url = urljoin(base_url, onclick_url)
                        if full_url not in [l[0] for l in links]:
                            # Try to get filename from title for onclick links too
                            title = link.get('title', '').strip()
                            fname = title if (title and any(ext in title.lower() for ext in FILE_EXTENSIONS)) else None
                            links.append((full_url, fname))
                
                if is_download and url and url not in [l[0] for l in links]:
                    links.append((url, suggested_filename))
        except:
            pass
        
        # If no links found and browser is available, try JavaScript rendering
        if not links and use_browser_fallback and self.browser:
            page = None
            try:
                page = self.browser.new_page()
                page.goto(base_url, wait_until='networkidle', timeout=REQUEST_TIMEOUT*1000)
                
                # Get rendered content
                rendered_html = page.content()
                
                # Recursively call this function with rendered HTML, but disable fallback to prevent infinite loop
                links = self.extract_download_links(rendered_html, base_url, use_browser_fallback=False)
            except:
                pass
            finally:
                if page:
                    page.close()
        
        return links
    
    def has_substantial_content(self, html: str, url: str = None) -> bool:
        """Check if HTML has substantial content.
        If initial check fails and browser is available, try rendering with Playwright.
        """
        def check_content_length(html_content: str) -> int:
            """Helper to check content length from HTML string"""
            try:
                soup = BeautifulSoup(html_content, 'html.parser')
                content_section = soup.find('main') or soup.find('body') or soup
                
                # Remove noise tags
                for tag in content_section.find_all(['script', 'style', 'nav', 'header', 'footer']):
                    tag.decompose()
                
                text = content_section.get_text()
                return len(text.strip())
            except:
                return 0
        
        try:
            # First attempt with provided HTML
            content_length = check_content_length(html)
            
            if content_length > 500:
                return True
            
            # If content is suspiciously short and we have browser + URL, try JavaScript rendering
            if content_length < 200 and url and self.browser:
                page = None
                try:
                    page = self.browser.new_page()
                    page.goto(url, wait_until='networkidle', timeout=REQUEST_TIMEOUT*1000)
                    rendered_html = page.content()
                    
                    # Re-check with rendered HTML
                    rendered_length = check_content_length(rendered_html)
                    return rendered_length > 500
                except:
                    return False
                finally:
                    if page:
                        page.close()
            
            return False
        except:
            return False
    
    def download_file(self, url: str, folder_path: str, init_id: str, link_num: int, file_num: int, response=None, suggested_filename: str = None) -> bool:
        """Download file to folder_path with standardized naming: InitiativeID_InternetlinkN_fileN.ext
        Can accept pre-fetched response to avoid duplicate requests.
        Special handling: .html files are saved as rendered versions using Playwright if available.
        Uses caching to prevent downloading the same URL twice within the same InternetLink.
        """
        # Check cache first - if this URL was already downloaded for this link, skip it
        existing_file_num = self._is_already_downloaded(url, link_num)
        if existing_file_num is not None:
            print(f"    ⊘ Duplicate skipped: already saved as file{existing_file_num}")
            return True  # Return True because file exists (not an error)
        
        try:
            if response is None:
                response = self.session.get(url, timeout=REQUEST_TIMEOUT, stream=True)
                response.raise_for_status()
            
            content_type = response.headers.get('Content-Type', '')
            
            # Try to get extension from URL first
            ext = self.get_file_extension(url)
            
            # If we got .bin (unknown), try Content-Disposition header
            if ext == '.bin' and response.headers.get('Content-Disposition'):
                cd = response.headers.get('Content-Disposition')
                # Simple regex to extract filename from Content-Disposition
                match = re.search(r'filename[^;=\n]*=["\']?([^"\'\n]+)', cd)
                if match:
                    filename_from_header = match.group(1)
                    # Try URL decoding
                    try:
                        filename_from_header = unquote(filename_from_header, encoding='utf-8')
                    except:
                        pass
                    if '.' in filename_from_header:
                        ext = '.' + filename_from_header.rsplit('.', 1)[1]
            
            # If still .bin, try Content-Type
            if ext == '.bin':
                ext = self.get_extension_from_content_type(content_type) or '.bin'
            
            # Special handling for HTML files: save rendered version if browser available
            if ext in ['.html', '.htm']:
                print(f"    ⚠ HTML file detected: {url[:60]}...")
                if self.browser:
                    print(f"    → Saving rendered HTML using browser")
                    success = self.save_page_as_pdf(url, folder_path, init_id, link_num, file_num)
                    if success:
                        self._mark_as_downloaded(url, link_num, file_num)
                    return success
                else:
                    print(f"    → Browser unavailable, saving raw HTML (may be empty)")
                    # Fall through to regular save, but warn user
            
            # Create standardized filename
            filename = f"{init_id}_InternetLink{link_num}_file{file_num}{ext}"
            
            filepath = os.path.join(folder_path, filename)
            
            # Write file in binary mode (no encoding issues)
            with open(filepath, 'wb') as f:
                for chunk in response.iter_content(8192):
                    f.write(chunk)
            
            # Mark as downloaded in cache
            self._mark_as_downloaded(url, link_num, file_num)
            
            # Print with UTF-8 encoding
            print(f"    ✓ Downloaded: {filename}")
            return True
        except Exception as e:
            print(f"    ✗ Failed: {str(e)[:50]}")
            return False
    
    def save_page_as_pdf(self, url: str, folder_path: str, init_id: str, link_num: int, file_num: int = None) -> bool:
        """Save webpage as PDF with flexible naming.
        
        Args:
            file_num: If provided, saves as _fileN.pdf (for download links)
                     If None, saves as _web.pdf (for informational pages)
        """
        if not self.browser:
            print("    ⚠ PDF skipped: browser unavailable")
            return False
        
        # Generate filename based on whether this is a download link or main page
        if file_num is not None:
            filename = f"{init_id}_InternetLink{link_num}_file{file_num}.pdf"
            success_msg = f"HTML saved as PDF: {filename}"
        else:
            filename = f"{init_id}_InternetLink{link_num}_web.pdf"
            success_msg = f"PDF saved: {filename}"
        
        filepath = os.path.join(folder_path, filename)
        
        page = None
        try:
            page = self.browser.new_page()
            page.goto(url, wait_until='networkidle', timeout=PDF_TIMEOUT*1000)
            page.pdf(path=filepath, format='A4', print_background=True)
            print(f"    ✓ {success_msg}")
            return True
        except Exception as e:
            print(f"    ✗ PDF failed: {str(e)[:50]}")
            return False
        finally:
            if page:
                page.close()
    
    def get_file_extension(self, url: str) -> str:
        path = urlparse(url).path.split('?')[0].split('#')[0]
        
        # FIRST: Check actual file extension (most precise)
        if '.' in path:
            potential_ext = '.' + path.split('.')[-1].lower()
            # Check if it's in our known extensions
            if potential_ext in FILE_EXTENSIONS:
                return potential_ext
            # Or if it's a reasonable length (likely a real extension)
            if len(potential_ext) <= 6:
                return potential_ext
        
        # SECOND: Scan path for known extensions (fallback for messy URLs)
        path_lower = path.lower()
        for ext in FILE_EXTENSIONS:
            if ext in path_lower:
                return ext
        
        return '.bin'
    
    def categorize_and_download(self, url: str, init_id: str, link_num: int) -> Tuple[str, str]:
        """Categorize URL and download files as needed.
        Cache is cleared at the start of each InternetLink to prevent duplicates within the same link.
        """
        # Clear cache for this InternetLink at the start
        self._clear_cache_for_link(link_num)
        
        if not url or not isinstance(url, str) or not url.strip():
            return "5", "Empty URL"
        
        url = url.strip()
        if not url.startswith(('http://', 'https://')):
            url = 'https://' + url
        
        link_folder = os.path.join(self.output_dir, f"{init_id}_InternetLink{link_num}")
        
        if self.is_generic_homepage(url):
            return "4", "Generic home page"
        
        if self.is_file_url(url):
            os.makedirs(link_folder, exist_ok=True)
            self.download_file(url, link_folder, init_id, link_num, file_num=1)
            return "3", "Direct file link"
        
        try:
            r = self.session.get(url, timeout=REQUEST_TIMEOUT, allow_redirects=True, stream=True)
            if r.status_code >= 400:
                return "5", f"HTTP {r.status_code}"
            
            ct = r.headers.get('Content-Type', '').lower()
            cd = r.headers.get('Content-Disposition', '')
            
            # Category 3: Direct file - Automatic download (Content-Disposition: attachment)
            if 'attachment' in cd.lower():
                os.makedirs(link_folder, exist_ok=True)
                self.download_file(url, link_folder, init_id, link_num, file_num=1, response=r)
                return "3", "Automatic download"
            
            # Category 3: Direct file (based on Content-Type)
            if any(x in ct for x in DOWNLOADABLE_CONTENT_TYPES):
                os.makedirs(link_folder, exist_ok=True)
                self.download_file(url, link_folder, init_id, link_num, file_num=1, response=r)
                return "3", f"File: {ct}"
            
            # HTML page - check for download links
            if 'text/html' in ct:
                # Get HTML with proper encoding
                r.encoding = r.apparent_encoding  # Auto-detect encoding
                html = r.text
                downloads = self.extract_download_links(html, url)  # Returns list of (url, suggested_filename) tuples
                content = self.has_substantial_content(html, url)  # Pass URL for JavaScript rendering fallback
                
                if downloads or content:
                    os.makedirs(link_folder, exist_ok=True)
                
                if downloads:
                    if content:
                        self.save_page_as_pdf(url, link_folder, init_id, link_num)  # file_num=None → saves as _web.pdf
                    # Download all files found on the page with sequential file numbers
                    file_counter = 1  # Track actual file numbers (not list position)
                    for furl, suggested_name in downloads:
                        # Check if already downloaded
                        if self.is_already_downloaded(furl, link_num) is None:
                            # Not downloaded yet, so download it
                            self.download_file(furl, link_folder, init_id, link_num, file_num=file_counter, suggested_filename=suggested_name)
                            file_counter += 1
                            time.sleep(0.3)
                        # If already downloaded, skip it (download_file would print the skip message)
                    return "2", f"Webpage with {file_counter - 1} files"
                elif content:
                    self.save_page_as_pdf(url, link_folder, init_id, link_num)  # file_num=None → saves as _web.pdf
                    return "1", "Informational page"
                else:
                    return "4", "Minimal content"
            else:
                return "5", f"Unknown type: {ct}"
        
        except Exception as e:
            return "5", f"Error: {str(e)[:50]}"


def process_country_links(df, country_code, inspector):
    data = df[df['CountryCode'] == country_code].copy()
    if data.empty:
        return pd.DataFrame()
    
    total_initiatives = len(data)
    results = []
    
    for idx, (_, row) in enumerate(data.iterrows(), start=1):
        init_id = str(row['InitiativeID']).split('/')[-1]
        result = {
            'InitiativeID': row['InitiativeID'],
            'SurveyYear': row['SurveyYear'],
            'CountryCode': country_code,
            'NameEnglish': row['NameEnglish']
        }
        
        # Calculate and display progress
        progress = int((idx / total_initiatives) * 100)
        print(f"\n  [{progress}% of {country_code} initiatives completed] {init_id}: {str(row['NameEnglish'])[:50]}...")
        
        for i in range(1, 10):
            col = f'InternetLinks{i}'
            url = row.get(col)
            if pd.notna(url) and isinstance(url, str) and url.strip():
                print(f"  {col}: {url[:60]}...")
                cat, exp = inspector.categorize_and_download(url, init_id, i)
                result[col] = f"{cat}: {exp}"
                print(f"    → Cat {cat}")
                time.sleep(DELAY_BETWEEN_REQUESTS)
            else:
                result[col] = ""
        results.append(result)
    
    return pd.DataFrame(results)


def main():    
    df = pd.read_excel(FILE_LINK)
    if df.iloc[0]['CountryCode'] == 'Country code':
        df = df.iloc[1:].reset_index(drop=True)
    
    countries = [c for c in df['CountryCode'].unique() if pd.notna(c)]
    print(f"\nCountries: {len(countries)}")
    
    country_input = input("\nEnter country code(s): ").strip().upper()
    if country_input == 'ALL':
        countries_to_process = countries
    else:
        countries_to_process = [c.strip() for c in country_input.split(',')]
    
    inspector = LinkInspector(OUTPUT_DIR, CHROMIUM_PATH)
    inspector.start_browser()
    
    try:
        all_results = []
        
        # Calculate total initiatives to process
        total_initiatives = sum(len(df[df['CountryCode'] == c]) for c in countries_to_process)
        print(f"\nTotal initiatives to process: {total_initiatives}")
        
        for country in countries_to_process:
            print(f"\n{'='*70}\nCOUNTRY: {country}\n{'='*70}")
            result_df = process_country_links(df, country, inspector)
            if not result_df.empty:
                all_results.append(result_df)
        
        if all_results:
            final = pd.concat(all_results, ignore_index=True)
            final.to_csv('LinkInspection_Results.csv', index=False, encoding='utf-8-sig')
            print(f"\n{'='*70}\nCOMPLETE! {len(final)} initiatives processed\n{'='*70}")
    finally:
        inspector.stop_browser()


if __name__ == "__main__":
    main()