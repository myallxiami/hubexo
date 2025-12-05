#!/usr/bin/env python3
"""
Python Web Scraper for Limmatwelle E-Paper
Extracts Baugesuch information from PDF page 13
"""

import requests
from bs4 import BeautifulSoup
import re
import json
from pathlib import Path
import pdfplumber
from datetime import datetime
import sys
import time
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager
try:
    import pytesseract
    from PIL import Image
    OCR_AVAILABLE = True
except ImportError:
    OCR_AVAILABLE = False
    print("Warning: pytesseract or Pillow not available. OCR functionality disabled.")


def get_epaper_page():
    """Access the e-paper website and get the HTML content."""
    url = "https://www.limmatwelle.ch/e-paper"
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
    }
    
    try:
        response = requests.get(url, headers=headers, timeout=30)
        response.raise_for_status()
        return response.text
    except requests.RequestException as e:
        print(f"Error accessing website: {e}")
        sys.exit(1)


def find_pdf_link(html_content):
    """Find the PDF link for the 22. Mai edition."""
    soup = BeautifulSoup(html_content, 'html.parser')
    
    # Look for links containing "22. Mai" or "22.05" or similar patterns
    target_date_patterns = [
        r'22\.\s*Mai',
        r'22\.\s*05',
        r'22\.05\.2025',
        r'22-05-2025',
        r'2025-05-22',
        r'woche_21',  # Sometimes editions are numbered
    ]
    
    # Find all links
    links = soup.find_all('a', href=True)
    
    for link in links:
        link_text = link.get_text().strip()
        href = link.get('href', '')
        
        # Check if link text or href contains the target date
        for pattern in target_date_patterns:
            if re.search(pattern, link_text, re.IGNORECASE) or re.search(pattern, href, re.IGNORECASE):
                # Construct full URL if relative
                if href.startswith('http'):
                    return href
                elif href.startswith('/'):
                    return f"https://www.limmatwelle.ch{href}"
                else:
                    return f"https://www.limmatwelle.ch/{href}"
    
    # Alternative: look for PDF links in iframes or embedded content
    iframes = soup.find_all('iframe')
    for iframe in iframes:
        src = iframe.get('src', '')
        if '.pdf' in src.lower():
            if src.startswith('http'):
                return src
            elif src.startswith('/'):
                return f"https://www.limmatwelle.ch{src}"
        # Check for Issuu embed
        if 'issuu.com' in src:
            return src
    
    # If not found, try to find any PDF link and let user know
    pdf_links = [link.get('href') for link in links if '.pdf' in link.get('href', '').lower()]
    if pdf_links:
        print(f"Warning: Could not find exact '22. Mai' link. Found PDF links: {pdf_links[:3]}")
        pdf_url = pdf_links[0]
        if not pdf_url.startswith('http'):
            pdf_url = f"https://www.limmatwelle.ch{pdf_url}" if pdf_url.startswith('/') else f"https://www.limmatwelle.ch/{pdf_url}"
        return pdf_url
    
    raise ValueError("Could not find PDF link for 22. Mai edition")


def extract_issuu_pdf_url(issuu_url):
    """Extract direct PDF URL from Issuu using API."""
    print("Extracting PDF URL from Issuu API...")
    
    # Extract publisher and document from URL
    match = re.search(r'issuu\.com/([^/]+)/docs/([^/?]+)', issuu_url)
    if not match:
        return None
    
    publisher = match.group(1)
    document = match.group(2)
    
    # Try Issuu reader API
    api_url = f"https://reader3.isu.pub/{publisher}/{document}/reader3_4.json"
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
    
    try:
        print(f"Accessing Issuu API: {api_url}")
        api_response = requests.get(api_url, headers=headers, timeout=30)
        api_response.raise_for_status()
        data = api_response.json()
        
        # Navigate through JSON to find PDF URL
        # The structure varies, so we'll try multiple paths
        if 'document' in data:
            doc = data['document']
            
            # Check various possible locations for PDF URL
            pdf_paths = [
                ['pdf'],
                ['document', 'pdf'],
                ['pages', 0, 'pdf'],  # Sometimes PDF is in first page
            ]
            
            for path in pdf_paths:
                current = doc
                try:
                    for key in path:
                        if isinstance(key, int):
                            if isinstance(current, list) and key < len(current):
                                current = current[key]
                            else:
                                break
                        else:
                            current = current.get(key)
                            if current is None:
                                break
                    
                    if current and isinstance(current, str) and '.pdf' in current.lower():
                        # Verify it's a valid PDF URL (not an ad)
                        if 'issuu.com' in current or 'isu.pub' in current:
                            print(f"Found PDF URL: {current}")
                            return current
                except (KeyError, TypeError, IndexError):
                    continue
            
            # Alternative: construct PDF URL from document ID
            # Sometimes we can get document ID from the data
            if 'documentId' in doc or 'id' in doc:
                doc_id = doc.get('documentId') or doc.get('id')
                if doc_id:
                    # Try common Issuu PDF URL patterns
                    pdf_urls = [
                        f"https://image.issuu.com/{doc_id}.pdf",
                        f"https://e.issuu.com/embed.html?documentId={doc_id}",
                    ]
                    for url in pdf_urls:
                        try:
                            test_response = requests.head(url, headers=headers, timeout=10, allow_redirects=True)
                            if test_response.status_code == 200:
                                content_type = test_response.headers.get('content-type', '').lower()
                                if 'pdf' in content_type:
                                    return url
                        except:
                            continue
        
        # If we can't get direct PDF, we'll use the API data to extract pages
        # Return the API data URL so we can use it later
        return None  # We'll handle this differently
        
    except Exception as e:
        print(f"API method failed: {e}")
        return None


def extract_issuu_pdf_url_selenium(issuu_url):
    """Fallback method using Selenium to extract PDF URL."""
    print("Using Selenium as fallback...")
    
    chrome_options = Options()
    chrome_options.add_argument('--headless')
    chrome_options.add_argument('--no-sandbox')
    chrome_options.add_argument('--disable-dev-shm-usage')
    chrome_options.add_argument('--disable-gpu')
    chrome_options.add_argument('--window-size=1920,1080')
    chrome_options.add_argument('user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36')
    
    driver = None
    try:
        service = Service(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=chrome_options)
        
        clean_url = issuu_url.split('?')[0]
        print(f"Accessing: {clean_url}")
        driver.get(clean_url)
        time.sleep(5)
        
        # Get page source and look for PDF references
        page_source = driver.page_source
        # Look for PDF URLs in JavaScript or data attributes
        pdf_urls = re.findall(r'https?://[^\s"\'<>]+\.pdf', page_source)
        if pdf_urls:
            # Filter out ad URLs
            valid_urls = [url for url in pdf_urls if 'issuu.com' in url or 'isu.pub' in url]
            if valid_urls:
                return valid_urls[0]
        
        return None
    except Exception as e:
        print(f"Selenium method failed: {e}")
        return None
    finally:
        if driver:
            driver.quit()


def extract_text_from_issuu_page_13(issuu_url):
    """Extract text from page 13 of Issuu document using OCR."""
    print("Extracting text from Issuu page 13 using API and OCR...")
    
    if not OCR_AVAILABLE:
        raise ValueError("OCR libraries not available. Please install pytesseract and Pillow.")
    
    match = re.search(r'issuu\.com/([^/]+)/docs/([^/?]+)', issuu_url)
    if not match:
        raise ValueError("Invalid Issuu URL")
    
    publisher = match.group(1)
    document = match.group(2)
    api_url = f"https://reader3.isu.pub/{publisher}/{document}/reader3_4.json"
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
    
    try:
        api_response = requests.get(api_url, headers=headers, timeout=30)
        api_response.raise_for_status()
        data = api_response.json()
        
        if 'document' not in data:
            raise ValueError("Could not get document data from Issuu API")
        
        doc = data['document']
        
        # Get pages information
        if 'pages' not in doc:
            raise ValueError("Could not find pages in document data")
        
        pages = doc['pages']
        print(f"Found {len(pages)} pages in document")
        
        # Extract text from page 13 (index 12)
        if len(pages) < 13:
            raise ValueError(f"Document has only {len(pages)} pages, but page 13 was requested")
        
        page_13 = pages[12]  # 0-indexed
        
        # Get page image URL - try different possible field names
        image_url = None
        for field in ['imageUri', 'uri', 'image', 'url', 'src']:
            if field in page_13:
                image_url = page_13[field]
                break
        
        if not image_url:
            # Sometimes the URL is constructed differently
            # Try to construct from document data
            if 'documentId' in doc:
                doc_id = doc['documentId']
                page_num = 13
                # Try common Issuu image URL patterns
                possible_urls = [
                    f"https://image.issuu.com/{doc_id}/pages/page_{page_num}.jpg",
                    f"https://image.issuu.com/{doc_id}/pages/{page_num}.jpg",
                ]
                for url in possible_urls:
                    try:
                        test_response = requests.head(url, headers=headers, timeout=5)
                        if test_response.status_code == 200:
                            image_url = url
                            break
                    except:
                        continue
        
        if not image_url:
            raise ValueError("Could not find image URL for page 13")
        
        # Ensure URL has scheme
        if not image_url.startswith('http'):
            image_url = f"https://{image_url}"
        
        # Download page 13 image
        print(f"Downloading page 13 image from: {image_url}")
        img_response = requests.get(image_url, headers=headers, timeout=30)
        img_response.raise_for_status()
        
        # Save as temporary image
        img_path = 'page_13_temp.jpg'
        with open(img_path, 'wb') as f:
            f.write(img_response.content)
        
        # Extract text using OCR
        print("Extracting text from image using OCR...")
        image = Image.open(img_path)
        # Try with German language first, then fallback to English
        try:
            text = pytesseract.image_to_string(image, lang='deu+eng')  # German and English
        except:
            # Fallback to English only if German not available
            text = pytesseract.image_to_string(image, lang='eng')
        
        # Also search other pages for "Baugesuch" if not found on page 13
        if 'Baugesuch' not in text and 'baugesuch' not in text.lower():
            print("Baugesuch not found on page 13, searching other pages...")
            # Search pages around page 13 (pages 10-16)
            for page_idx in range(9, min(16, len(pages))):  # pages 10-16 (0-indexed: 9-15)
                if page_idx == 12:  # Skip page 13, already processed
                    continue
                try:
                    page = pages[page_idx]
                    page_image_url = None
                    for field in ['imageUri', 'uri', 'image', 'url', 'src']:
                        if field in page:
                            page_image_url = page[field]
                            break
                    
                    if page_image_url:
                        if not page_image_url.startswith('http'):
                            page_image_url = f"https://{page_image_url}"
                        
                        print(f"Checking page {page_idx + 1} for Baugesuch...")
                        page_img_response = requests.get(page_image_url, headers=headers, timeout=30)
                        page_img_response.raise_for_status()
                        
                        page_img_path = f'page_{page_idx + 1}_temp.jpg'
                        with open(page_img_path, 'wb') as f:
                            f.write(page_img_response.content)
                        
                        page_image = Image.open(page_img_path)
                        try:
                            page_text = pytesseract.image_to_string(page_image, lang='deu+eng')
                        except:
                            page_text = pytesseract.image_to_string(page_image, lang='eng')
                        
                        if 'Baugesuch' in page_text or 'baugesuch' in page_text.lower():
                            if 'würenlos' in page_text.lower() or 'wurenlos' in page_text.lower():
                                print(f"Found Baugesuch on page {page_idx + 1}!")
                                text = page_text  # Use the page with Baugesuch
                                break
                except Exception as e:
                    print(f"Error checking page {page_idx + 1}: {e}")
                    continue
        
        # Return the text (either from page 13 or from the page where Baugesuch was found)
        return text
        
    except Exception as e:
        print(f"Error extracting text from Issuu: {e}")
        raise


def download_pdf(pdf_url, output_path='epaper.pdf'):
    """Download the PDF file."""
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
    }
    
    # Check if URL is Issuu - this shouldn't happen as we handle it in main
    if 'issuu.com' in pdf_url:
        raise ValueError("Issuu URLs should be handled separately in main() function")
    
    try:
        print(f"Downloading PDF from: {pdf_url}")
        response = requests.get(pdf_url, headers=headers, timeout=60, stream=True, allow_redirects=True)
        response.raise_for_status()
        
        # Check if response is actually a PDF
        content_type = response.headers.get('content-type', '').lower()
        if 'pdf' not in content_type and not pdf_url.endswith('.pdf'):
            # Might be HTML, try to find PDF link in the response
            if 'text/html' in content_type:
                print("Response is HTML, searching for PDF link...")
                soup = BeautifulSoup(response.text, 'html.parser')
                pdf_links = soup.find_all('a', href=re.compile(r'\.pdf'))
                if pdf_links:
                    pdf_url = pdf_links[0].get('href')
                    if not pdf_url.startswith('http'):
                        pdf_url = f"https://{pdf_url.split('/')[2]}{pdf_url}" if pdf_url.startswith('/') else pdf_url
                    response = requests.get(pdf_url, headers=headers, timeout=60, stream=True)
        
        with open(output_path, 'wb') as f:
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)
        
        # Verify it's a valid PDF
        try:
            with open(output_path, 'rb') as f:
                header = f.read(4)
                if header != b'%PDF':
                    raise ValueError("Downloaded file is not a valid PDF")
        except Exception as e:
            print(f"Warning: Downloaded file may not be a valid PDF: {e}")
        
        print(f"PDF downloaded successfully: {output_path}")
        return output_path
    except requests.RequestException as e:
        print(f"Error downloading PDF: {e}")
        sys.exit(1)


def extract_page_13(pdf_path):
    """Extract text from page 13 of the PDF."""
    try:
        with pdfplumber.open(pdf_path) as pdf:
            if len(pdf.pages) < 13:
                print(f"Warning: PDF has only {len(pdf.pages)} pages, but page 13 was requested")
                return None
            
            page = pdf.pages[12]  # 0-indexed, so page 13 is index 12
            text = page.extract_text()
            
            if not text:
                # Try extracting with layout preservation
                text = page.extract_text(layout=True)
            
            return text
    except Exception as e:
        print(f"Error extracting text from PDF: {e}")
        sys.exit(1)


def parse_baugesuch(text):
    """Parse baugesuch information from gemeinde wurenlos."""
    if not text:
        return []
    
    results = []
    
    # Split by "Baugesuchspublikation" to get individual entries
    # Each entry starts with "Baugesuchspublikation"
    sections = re.split(r'Baugesuchspublikation', text, flags=re.IGNORECASE)
    
    for section in sections:
        # Skip empty sections
        if not section.strip():
            continue
        
        # Check if this section mentions Würenlos or Wurenlos
        if not re.search(r'würenlos|wurenlos', section, re.IGNORECASE):
            continue
        
        # Check if it contains "Baugesuch Nr."
        if not re.search(r'Baugesuch\s+Nr\.', section, re.IGNORECASE):
            continue
        
        baugesuch_data = {}
        
        # Find the boundaries of this Baugesuch entry
        # It starts with "Baugesuchspublikation" and ends with "BAUVERWALTUNG WÜRENLOS"
        entry_match = re.search(
            r'Baugesuchspublikation.*?BAUVERWALTUNG\s+WÜRENLOS',
            section, re.IGNORECASE | re.DOTALL
        )
        if not entry_match:
            # Try without the ending
            entry_match = re.search(
                r'Baugesuchspublikation.*',
                section, re.IGNORECASE | re.DOTALL
            )
        
        if entry_match:
            entry_text = entry_match.group(0)
        else:
            entry_text = section
        
        # Extract Bauherrschaft - simple pattern that works
        # Find Bauherrschaft and get text until next field
        bauherrschaft_match = re.search(r'Bauherrschaft[:\s]*([^\n]+(?:\n(?!Bauvorhaben|Lage|Zone|Zusatzgesuch|Gesuchsauflage|BAUVERWALTUNG)[^\n]+)*)', entry_text, re.IGNORECASE | re.DOTALL)
        if bauherrschaft_match:
            baugesuch_data['Bauherrschaft'] = re.sub(r'\s+', ' ', bauherrschaft_match.group(1)).strip()
            # Remove trailing commas and clean up
            baugesuch_data['Bauherrschaft'] = re.sub(r',\s*$', '', baugesuch_data['Bauherrschaft'])
        
        # Extract Bauvorhaben
        bauvorhaben_match = re.search(r'Bauvorhaben[:\s]*([^\n]+(?:\n[^\n]+)*?)(?=\n\s*Lage|\n\s*Zone|\n\s*Zusatzgesuch|\n\s*Gesuchsauflage|BAUVERWALTUNG|$)', entry_text, re.IGNORECASE | re.DOTALL)
        if bauvorhaben_match:
            baugesuch_data['Bauvorhaben'] = re.sub(r'\s+', ' ', bauvorhaben_match.group(1)).strip()
            # Remove any duplicate "Bauvorhaben:" that might appear
            baugesuch_data['Bauvorhaben'] = re.sub(r'^Bauvorhaben[:\s]*', '', baugesuch_data['Bauvorhaben'], flags=re.IGNORECASE)
        
        # Extract Lage
        lage_match = re.search(r'Lage[:\s]*([^\n]+(?:\n[^\n]+)*?)(?=\n\s*Zone|\n\s*Zusatzgesuch|\n\s*Gesuchsauflage|BAUVERWALTUNG|$)', entry_text, re.IGNORECASE | re.DOTALL)
        if lage_match:
            baugesuch_data['Lage'] = re.sub(r'\s+', ' ', lage_match.group(1)).strip()
            # Remove any duplicate "Lage:" that might appear
            baugesuch_data['Lage'] = re.sub(r'^Lage[:\s]*', '', baugesuch_data['Lage'], flags=re.IGNORECASE)
        
        # Extract Zone
        zone_match = re.search(r'Zone[:\s]*([^\n]+(?:\n[^\n]+)*?)(?=\n\s*Zusatzgesuch|\n\s*Gesuchsauflage|BAUVERWALTUNG|$)', entry_text, re.IGNORECASE | re.DOTALL)
        if zone_match:
            baugesuch_data['Zone'] = re.sub(r'\s+', ' ', zone_match.group(1)).strip()
            # Remove any duplicate "Zone:" that might appear
            baugesuch_data['Zone'] = re.sub(r'^Zone[:\s]*', '', baugesuch_data['Zone'], flags=re.IGNORECASE)
        
        # Extract Zusatzgesuch
        zusatz_match = re.search(r'Zusatzgesuch[:\s]*([^\n]+(?:\n[^\n]+)*?)(?=\n\s*Gesuchsauflage|BAUVERWALTUNG|$)', entry_text, re.IGNORECASE | re.DOTALL)
        if zusatz_match:
            baugesuch_data['Zusatzgesuch'] = re.sub(r'\s+', ' ', zusatz_match.group(1)).strip()
            # Remove any duplicate "Zusatzgesuch:" that might appear
            baugesuch_data['Zusatzgesuch'] = re.sub(r'^Zusatzgesuch[:\s]*', '', baugesuch_data['Zusatzgesuch'], flags=re.IGNORECASE)
        
        # Extract "others" - the paragraph marked in red (Gesuchsauflage paragraph)
        # This should be the paragraph between Zusatzgesuch and BAUVERWALTUNG
        others_match = re.search(
            r'Gesuchsauflage[^\n]*(?:\n[^\n]*(?!(?:BAUVERWALTUNG|Baugesuchspublikation|Baugesuch\s+Nr\.))[^\n]*)*',
            entry_text, re.IGNORECASE | re.DOTALL
        )
        if others_match:
            others_text = others_match.group(0).strip()
            # Stop at BAUVERWALTUNG
            others_text = re.sub(r'BAUVERWALTUNG.*$', '', others_text, flags=re.IGNORECASE | re.DOTALL)
            # Clean up the text
            others_text = re.sub(r'\s+', ' ', others_text).strip()
            baugesuch_data['others'] = others_text
        
        # Only add if we have at least Bauherrschaft (minimum required field)
        if 'Bauherrschaft' in baugesuch_data:
            results.append(baugesuch_data)
    
    return results


def main():
    """Main execution function."""
    print("Starting web scraper...")
    
    # Step 1: Access the e-paper website
    print("\nStep 1: Accessing e-paper website...")
    html_content = get_epaper_page()
    
    # Step 2: Find and download the PDF
    print("\nStep 2: Finding PDF link...")
    pdf_url = find_pdf_link(html_content)
    print(f"Found PDF URL: {pdf_url}")
    
    # Step 3: Extract page 13
    print("\nStep 3: Extracting text from page 13...")
    
    # Check if it's an Issuu URL
    if 'issuu.com' in pdf_url:
        # Use Issuu API method
        page_13_text = extract_text_from_issuu_page_13(pdf_url)
    else:
        # Regular PDF download
        pdf_path = download_pdf(pdf_url, 'epaper_22_mai.pdf')
        page_13_text = extract_page_13(pdf_path)
    
    if page_13_text:
        # Save page 13 text for debugging
        with open('page_13_text.txt', 'w', encoding='utf-8') as f:
            f.write(page_13_text)
        print("Page 13 text saved to page_13_text.txt for reference")
    
    # Step 4: Parse baugesuch information
    print("\nStep 4: Parsing baugesuch information...")
    # Debug: check if Baugesuch is in the text
    if page_13_text and ('Baugesuch' in page_13_text or 'baugesuch' in page_13_text.lower()):
        print(f"Found 'Baugesuch' in text (length: {len(page_13_text)})")
    baugesuch_results = parse_baugesuch(page_13_text)
    
    if not baugesuch_results:
        print("Warning: No baugesuch information found for gemeinde wurenlos")
        print("\nPage 13 text preview (first 1000 chars):")
        print(page_13_text[:1000] if page_13_text else "No text extracted")
        # Also check if Baugesuch is actually in the text
        if page_13_text and ('Baugesuch' in page_13_text or 'baugesuch' in page_13_text.lower()):
            print("\nBaugesuch IS in the text, but parsing failed. Checking sections...")
            sections = re.split(r'Baugesuchspublikation', page_13_text, flags=re.IGNORECASE)
            print(f"Split into {len(sections)} sections")
            for i, s in enumerate(sections[:3]):
                if 'würenlos' in s.lower() or 'wurenlos' in s.lower():
                    print(f"Section {i} mentions Würenlos, length: {len(s)}")
                    if 'Baugesuch' in s or 'baugesuch' in s.lower():
                        print(f"  Section {i} contains Baugesuch")
    
    # Step 5: Output JSON
    print("\nStep 5: Generating JSON output...")
    output_data = baugesuch_results if baugesuch_results else []
    
    output_file = 'baugesuch_results.json'
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(output_data, f, ensure_ascii=False, indent=2)
    
    print(f"\nResults saved to {output_file}:")
    print(json.dumps(output_data, ensure_ascii=False, indent=2))
    
    return output_data


if __name__ == "__main__":
    main()

