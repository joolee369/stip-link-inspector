# Link Inspector

A resilient web-scraping and archival tool built to validate and enrich a large policy-initiative dataset by visiting and categorizing thousands of linked websites.

## Context

As part of a data quality project, I needed to verify and archive information from **8,000+ websites across 60+ countries**, referenced in a survey dataset of science, technology, and innovation policy initiatives. The websites had no consistent structure: different file formats, inconsistent URL patterns, JavaScript-rendered pages, broken links, and varying levels of accessibility.

The goal was twofold:
1. **Archive** each linked page as a PDF, so the reference wouldn't be lost if the site later went offline or changed.
2. **Download** any attached policy documents (PDFs, Word docs, spreadsheets, etc.) found on those pages.

## What it does

- Visits a URL and classifies it into one of several categories (direct file, webpage with downloadable attachments, informational page with no attachments, broken/inaccessible link, etc.)
- Detects downloadable files through multiple signals: file extensions in the URL, `Content-Type` headers, `Content-Disposition` headers, and link text/attributes — since not all sites expose files the same way
- Falls back to full JavaScript rendering (via Playwright) when a page's real content only loads client-side, which a simple HTTP request would miss
- Archives informational pages as PDFs so the content survives even if the original site disappears
- Deduplicates downloads within a given set of links to avoid saving the same file twice
- Writes a structured results CSV summarizing what was found for every link, so downstream users can see coverage and gaps at a glance

## Why it's built this way

The main technical challenge wasn't writing a scraper that works — it was writing one robust enough to survive contact with thousands of real-world websites that were never designed to be scraped consistently. That meant iterating on failure cases (timeouts, redirects, unusual content types, JS-only pages) as they came up, rather than assuming a single method would generalize.

The second design goal was **legibility for whoever came after me**. Filenames are standardized and traceable back to their source record, the categorization logic is broken into named, inspectable methods rather than one large function, and the output is a clean CSV rather than scattered logs. A tool that only works on the author's machine, in the author's head, isn't actually finished — this was built so someone else on the team could pick it up, understand what each category means, and keep running it without starting over.

## Results

- 8,000+ source websites processed across 60+ countries
- 3,429 pages archived as PDFs
- 18,504 files downloaded and categorized

## Stack

Python, `requests`, `BeautifulSoup`, `Playwright` (for JavaScript-rendered pages), `pandas` (for input/output data handling).

## Note on scope

This repository contains the scraping tool itself. The underlying dataset and target websites were part of a professional engagement and are not included here.
