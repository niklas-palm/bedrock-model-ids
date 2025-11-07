import json
import boto3
import os
from datetime import datetime, timedelta
from decimal import Decimal
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

dynamodb = boto3.resource('dynamodb')
table = dynamodb.Table(os.environ.get('TABLE_NAME', 'bedrock-inference-profiles-cache'))

CACHE_TTL_HOURS = int(os.environ.get('CACHE_TTL_HOURS', '6'))
CACHE_KEY = 'bedrock-data-cache'
REGIONS = os.environ.get('REGIONS', 'us-east-1').split(',')


def lambda_handler(event, context):
    """
    Lambda function to list Bedrock models and inference profiles across multiple regions.
    """
    try:
        cached_data = get_from_cache()
        if cached_data:
            return build_response(event, cached_data, from_cache=True)

        data = fetch_all_data()
        cache_data(data)

        return build_response(event, data, from_cache=False)

    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
        return {
            'statusCode': 500,
            'headers': get_headers(event, 'application/json'),
            'body': json.dumps({
                'error': str(e)
            })
        }


def get_from_cache():
    """Retrieve cached data from DynamoDB."""
    try:
        response = table.get_item(Key={'id': CACHE_KEY})
        if 'Item' in response:
            item = response['Item']
            if item.get('ttl', 0) > int(datetime.now().timestamp()):
                return item['data']
        return None
    except Exception as e:
        print(f"Cache read error: {e}")
        return None


def cache_data(data):
    """Store data in DynamoDB with TTL."""
    try:
        ttl_timestamp = int((datetime.now() + timedelta(hours=CACHE_TTL_HOURS)).timestamp())
        table.put_item(
            Item={
                'id': CACHE_KEY,
                'data': json.loads(json.dumps(data), parse_float=Decimal),
                'ttl': ttl_timestamp,
                'updated_at': datetime.now().isoformat()
            }
        )
    except Exception as e:
        print(f"Cache write error: {e}")


def fetch_all_data():
    """Fetch all models and inference profiles from multiple regions."""
    print(f"Fetching data from {len(REGIONS)} regions: {REGIONS}")

    region_data = {}

    # Fetch data from all regions in parallel
    with ThreadPoolExecutor(max_workers=len(REGIONS)) as executor:
        future_to_region = {
            executor.submit(fetch_region_data, region): region
            for region in REGIONS
        }

        for future in as_completed(future_to_region):
            region = future_to_region[future]
            try:
                region_data[region] = future.result()
                print(f"Successfully fetched data from {region}")
            except Exception as e:
                print(f"Error fetching data from {region}: {e}")
                region_data[region] = {
                    'error': str(e),
                    'models': [],
                    'profiles': []
                }

    # Aggregate data across regions
    aggregated = aggregate_multi_region_data(region_data)

    return {
        'timestamp': datetime.now().isoformat(),
        'regions_queried': REGIONS,
        'summary_by_region': {
            region: {
                'foundation_models_count': len(data['models']),
                'inference_profiles_count': len(data['profiles']),
                'error': data.get('error')
            }
            for region, data in region_data.items()
        },
        **aggregated
    }


def fetch_region_data(region):
    """Fetch models and profiles for a specific region."""
    bedrock_client = boto3.client('bedrock', region_name=region)

    models = []
    profiles = []

    # Fetch foundation models
    try:
        response = bedrock_client.list_foundation_models()
        model_summaries = response.get('modelSummaries', [])

        for model in model_summaries:
            models.append({
                'modelId': model.get('modelId'),
                'modelName': model.get('modelName'),
                'providerName': model.get('providerName'),
                'modelArn': model.get('modelArn'),
                'inputModalities': model.get('inputModalities', []),
                'outputModalities': model.get('outputModalities', []),
                'responseStreamingSupported': model.get('responseStreamingSupported', False),
                'customizationsSupported': model.get('customizationsSupported', []),
                'inferenceTypesSupported': model.get('inferenceTypesSupported', [])
            })
    except Exception as e:
        print(f"Error fetching models in {region}: {e}")

    # Fetch inference profiles
    try:
        next_token = None
        while True:
            params = {'maxResults': 100}
            if next_token:
                params['nextToken'] = next_token

            response = bedrock_client.list_inference_profiles(**params)
            profile_summaries = response.get('inferenceProfileSummaries', [])

            for profile in profile_summaries:
                profiles.append({
                    'inferenceProfileId': profile.get('inferenceProfileId'),
                    'inferenceProfileName': profile.get('inferenceProfileName'),
                    'inferenceProfileArn': profile.get('inferenceProfileArn'),
                    'type': profile.get('type'),
                    'status': profile.get('status'),
                    'models': [m.get('modelArn') for m in profile.get('models', [])]
                })

            next_token = response.get('nextToken')
            if not next_token:
                break
    except Exception as e:
        print(f"Error fetching profiles in {region}: {e}")

    return {
        'models': models,
        'profiles': profiles
    }


def aggregate_multi_region_data(region_data):
    """Aggregate data across regions to show availability."""

    # Aggregate foundation models by ID
    models_by_id = defaultdict(lambda: {
        'available_in_regions': [],
        'details_by_region': {},
        'modelName': None,
        'providerName': None
    })

    for region, data in region_data.items():
        for model in data['models']:
            model_id = model['modelId']
            models_by_id[model_id]['available_in_regions'].append(region)
            models_by_id[model_id]['details_by_region'][region] = model
            models_by_id[model_id]['modelName'] = model['modelName']
            models_by_id[model_id]['providerName'] = model['providerName']

    # Aggregate inference profiles by ID
    profiles_by_id = defaultdict(lambda: {
        'available_in_regions': [],
        'details_by_region': {},
        'inferenceProfileName': None,
        'type': None
    })

    for region, data in region_data.items():
        for profile in data['profiles']:
            profile_id = profile['inferenceProfileId']
            profiles_by_id[profile_id]['available_in_regions'].append(region)
            profiles_by_id[profile_id]['details_by_region'][region] = profile
            profiles_by_id[profile_id]['inferenceProfileName'] = profile['inferenceProfileName']
            profiles_by_id[profile_id]['type'] = profile['type']

    # Extract base model ID from inference profile ID
    def extract_base_model_id(profile_id):
        """Extract base model ID from inference profile ID.
        e.g., 'us.anthropic.claude-3-5-sonnet-20241022-v2:0' -> 'anthropic.claude-3-5-sonnet-20241022-v2:0'
        """
        parts = profile_id.split('.', 1)
        if len(parts) == 2:
            return parts[1]
        return profile_id

    # Link profiles to model IDs
    profiles_by_base_model = defaultdict(list)
    for profile_id, profile_data in profiles_by_id.items():
        base_model_id = extract_base_model_id(profile_id)
        profiles_by_base_model[base_model_id].append({
            'profileId': profile_id,
            'profileName': profile_data['inferenceProfileName'],
            'type': profile_data['type'],
            'available_in_regions': sorted(profile_data['available_in_regions']),
            'region_count': len(profile_data['available_in_regions'])
        })

    # Group by model name (provider + name)
    models_by_name = defaultdict(lambda: {
        'providerName': None,
        'model_ids': {}
    })

    for model_id, model_data in models_by_id.items():
        model_name = model_data['modelName']
        provider = model_data['providerName']

        # Create a composite key for grouping
        name_key = f"{provider} - {model_name}"

        models_by_name[name_key]['providerName'] = provider
        models_by_name[name_key]['modelName'] = model_name
        models_by_name[name_key]['model_ids'][model_id] = {
            'modelId': model_id,
            'foundation_available_in_regions': sorted(model_data['available_in_regions']),
            'foundation_region_count': len(model_data['available_in_regions']),
            'inference_profiles': profiles_by_base_model.get(model_id, []),
            'details_by_region': model_data['details_by_region']
        }

    return {
        'models_by_name': {
            name_key: {
                'providerName': data['providerName'],
                'modelName': data['modelName'],
                'model_id_count': len(data['model_ids']),
                'model_ids': data['model_ids']
            }
            for name_key, data in sorted(models_by_name.items())
        },
        'total_unique_model_names': len(models_by_name),
        'total_unique_model_ids': len(models_by_id),
        'total_unique_profiles': len(profiles_by_id)
    }


def is_browser_request(event):
    """Check if request is from a browser by looking at Accept header."""
    headers = event.get('headers', {})
    accept = headers.get('accept', '') or headers.get('Accept', '')
    return 'text/html' in accept


def build_response(event, data, from_cache=False):
    """Build HTTP response with browser detection."""
    response_data = {
        'cached': from_cache,
        'cache_ttl_hours': CACHE_TTL_HOURS,
        **data
    }

    if is_browser_request(event):
        return {
            'statusCode': 200,
            'headers': get_headers(event, 'text/html'),
            'body': render_html(response_data)
        }
    else:
        return {
            'statusCode': 200,
            'headers': get_headers(event, 'application/json'),
            'body': json.dumps(response_data, indent=2, default=str)
        }


def render_html(data):
    """Render data as formatted HTML with hierarchical expandable model view."""

    regions = data.get('regions_queried', [])
    summary = data.get('summary_by_region', {})
    models_by_name = data.get('models_by_name', {})

    # Build region summary HTML
    region_cards = []
    for region in regions:
        region_summary = summary.get(region, {})
        models_count = region_summary.get('foundation_models_count', 0)
        profiles_count = region_summary.get('inference_profiles_count', 0)
        error = region_summary.get('error')

        error_indicator = f'<div class="error-badge">Error</div>' if error else ''

        region_cards.append(f"""
            <div class="region-card">
                <div class="region-name">{region}{error_indicator}</div>
                <div class="region-stats">
                    <div class="region-stat">
                        <div class="region-stat-value">{models_count}</div>
                        <div class="region-stat-label">Models</div>
                    </div>
                    <div class="region-stat">
                        <div class="region-stat-value">{profiles_count}</div>
                        <div class="region-stat-label">Profiles</div>
                    </div>
                </div>
            </div>
        """)

    region_cards_html = ''.join(region_cards)

    # Build hierarchical expandable model list
    model_items = []

    for name_key, model_group in sorted(models_by_name.items()):
        provider = model_group['providerName']
        model_name = model_group['modelName']
        model_ids = model_group['model_ids']

        # Build model IDs sections
        model_id_items = []
        for model_id, model_id_data in sorted(model_ids.items()):
            foundation_regions = model_id_data['foundation_available_in_regions']
            foundation_count = model_id_data['foundation_region_count']
            inference_profiles = model_id_data['inference_profiles']

            # Foundation region badges
            foundation_badges = ''.join([
                f'<span class="region-badge">{r}</span>'
                for r in foundation_regions
            ])

            # Inference profiles list
            profiles_html = ''
            if inference_profiles:
                profile_items = []
                for profile in inference_profiles:
                    profile_id = profile['profileId']
                    profile_regions = profile['available_in_regions']
                    profile_count = profile['region_count']
                    profile_badges = ''.join([
                        f'<span class="region-badge">{r}</span>'
                        for r in profile_regions
                    ])
                    profile_items.append(f"""
                        <div class="profile-item">
                            <div class="profile-id-container">
                                <div class="profile-id">{profile_id}</div>
                                <button class="copy-btn" onclick="copyToClipboard('{profile_id}')" title="Copy to clipboard">
                                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                        <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
                                        <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
                                    </svg>
                                </button>
                            </div>
                            <div class="profile-regions">
                                <span class="profile-count">{profile_count}/{len(regions)}</span>
                                {profile_badges}
                            </div>
                        </div>
                    """)
                profiles_html = f"""
                    <div class="profiles-section">
                        <div class="section-label">Inference Profiles:</div>
                        {''.join(profile_items)}
                    </div>
                """

            model_id_items.append(f"""
                <details class="model-id-details">
                    <summary class="model-id-summary">
                        <span class="model-id-text">{model_id}</span>
                        <button class="copy-btn copy-btn-summary" onclick="event.stopPropagation(); copyToClipboard('{model_id}');" title="Copy to clipboard">
                            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
                                <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
                            </svg>
                        </button>
                        <span class="count-badge">{foundation_count}/{len(regions)} regions</span>
                        {f'<span class="profile-badge">{len(inference_profiles)} profiles</span>' if inference_profiles else ''}
                    </summary>
                    <div class="model-id-content">
                        <div class="foundation-section">
                            <div class="section-label">Foundation Model Regions:</div>
                            <div class="region-list">{foundation_badges or '<span class="no-data">None</span>'}</div>
                        </div>
                        {profiles_html}
                    </div>
                </details>
            """)

        model_ids_html = ''.join(model_id_items)

        model_items.append(f"""
            <details class="model-name-details">
                <summary class="model-name-summary">
                    <span class="provider-tag">{provider}</span>
                    <span class="model-name-text">{model_name}</span>
                    <span class="model-id-count">{len(model_ids)} variant{"s" if len(model_ids) > 1 else ""}</span>
                </summary>
                <div class="model-name-content">
                    {model_ids_html}
                </div>
            </details>
        """)

    models_list_html = ''.join(model_items)

    json_str = json.dumps(data, indent=2, default=str)

    return f"""<!DOCTYPE html>
<html>
<head>
    <title>Bedrock Model IDs - Multi-Region</title>
    <style>
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            max-width: 1400px;
            margin: 40px auto;
            padding: 20px;
            background: #f5f5f5;
        }}
        .container {{
            background: white;
            border-radius: 8px;
            padding: 30px;
            box-shadow: 0 2px 4px rgba(0,0,0,0.1);
            margin-bottom: 20px;
        }}
        h1 {{
            color: #232F3E;
            margin-top: 0;
        }}
        h2 {{
            color: #232F3E;
            margin-top: 30px;
            margin-bottom: 15px;
            border-bottom: 2px solid #f0f0f0;
            padding-bottom: 10px;
        }}
        .badge {{
            display: inline-block;
            padding: 4px 12px;
            border-radius: 12px;
            font-size: 12px;
            font-weight: 600;
            margin-left: 10px;
        }}
        .cached {{
            background: #e3f2fd;
            color: #1976d2;
        }}
        .fresh {{
            background: #e8f5e9;
            color: #388e3c;
        }}
        .stats {{
            display: flex;
            gap: 20px;
            margin: 20px 0;
        }}
        .stat {{
            background: #f8f9fa;
            padding: 15px 20px;
            border-radius: 6px;
            flex: 1;
        }}
        .stat-label {{
            font-size: 12px;
            color: #6c757d;
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }}
        .stat-value {{
            font-size: 24px;
            font-weight: 600;
            color: #232F3E;
            margin-top: 5px;
        }}
        .regions-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 15px;
            margin: 20px 0;
        }}
        .region-card {{
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
            padding: 20px;
            border-radius: 8px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.1);
        }}
        .region-name {{
            font-size: 16px;
            font-weight: 600;
            margin-bottom: 15px;
        }}
        .region-stats {{
            display: flex;
            gap: 15px;
        }}
        .region-stat {{
            flex: 1;
        }}
        .region-stat-value {{
            font-size: 28px;
            font-weight: 700;
        }}
        .region-stat-label {{
            font-size: 11px;
            opacity: 0.9;
            margin-top: 4px;
        }}
        .error-badge {{
            display: inline-block;
            background: #ff6b6b;
            color: white;
            padding: 2px 8px;
            border-radius: 4px;
            font-size: 10px;
            margin-left: 8px;
        }}

        /* Hierarchical details styling */
        .model-name-details {{
            margin: 15px 0;
            border: 1px solid #e0e0e0;
            border-radius: 6px;
            overflow: hidden;
        }}
        .model-name-summary {{
            cursor: pointer;
            padding: 16px;
            background: #f8f9fa;
            font-weight: 600;
            font-size: 15px;
            user-select: none;
            display: flex;
            align-items: center;
            gap: 10px;
            transition: background 0.2s;
        }}
        .model-name-summary:hover {{
            background: #e9ecef;
        }}
        .provider-tag {{
            background: #667eea;
            color: white;
            padding: 4px 10px;
            border-radius: 4px;
            font-size: 12px;
            font-weight: 600;
        }}
        .model-name-text {{
            flex: 1;
            color: #232F3E;
        }}
        .model-id-count {{
            color: #6c757d;
            font-size: 13px;
            font-weight: 500;
        }}
        .model-name-content {{
            padding: 10px 16px 16px 16px;
            background: white;
        }}

        .model-id-details {{
            margin: 12px 0;
            border: 1px solid #dee2e6;
            border-radius: 4px;
            background: white;
        }}
        .model-id-summary {{
            cursor: pointer;
            padding: 12px;
            background: #ffffff;
            font-weight: 500;
            font-size: 14px;
            user-select: none;
            display: flex;
            align-items: center;
            gap: 8px;
            transition: background 0.2s;
        }}
        .model-id-summary:hover {{
            background: #f8f9fa;
        }}
        .model-id-text {{
            flex: 1;
            font-family: 'Monaco', 'Courier New', monospace;
            font-size: 13px;
            color: #495057;
        }}
        .count-badge {{
            background: #e3f2fd;
            color: #1976d2;
            padding: 3px 10px;
            border-radius: 12px;
            font-size: 11px;
            font-weight: 600;
        }}
        .profile-badge {{
            background: #fff3cd;
            color: #856404;
            padding: 3px 10px;
            border-radius: 12px;
            font-size: 11px;
            font-weight: 600;
        }}
        .model-id-content {{
            padding: 12px;
            background: #fafbfc;
            border-top: 1px solid #dee2e6;
        }}

        .foundation-section, .profiles-section {{
            margin: 12px 0;
        }}
        .section-label {{
            font-size: 12px;
            font-weight: 600;
            color: #6c757d;
            text-transform: uppercase;
            letter-spacing: 0.5px;
            margin-bottom: 8px;
        }}
        .region-list {{
            margin-top: 8px;
        }}
        .region-badge {{
            display: inline-block;
            background: #e3f2fd;
            color: #1976d2;
            padding: 4px 10px;
            border-radius: 4px;
            font-size: 12px;
            font-weight: 500;
            margin: 3px;
        }}

        .profile-item {{
            background: white;
            padding: 10px;
            margin: 8px 0;
            border-radius: 4px;
            border: 1px solid #e0e0e0;
        }}
        .profile-id-container {{
            display: flex;
            align-items: center;
            gap: 8px;
            margin-bottom: 6px;
        }}
        .profile-id {{
            font-family: 'Monaco', 'Courier New', monospace;
            font-size: 13px;
            color: #232F3E;
            font-weight: 500;
            flex: 1;
        }}
        .profile-regions {{
            display: flex;
            align-items: center;
            gap: 8px;
            flex-wrap: wrap;
        }}
        .profile-count {{
            font-size: 12px;
            font-weight: 600;
            color: #667eea;
        }}
        .no-data {{
            color: #9e9e9e;
            font-style: italic;
            font-size: 13px;
        }}

        /* Copy button styling */
        .copy-btn {{
            background: transparent;
            border: 1px solid #dee2e6;
            border-radius: 4px;
            padding: 4px 6px;
            cursor: pointer;
            color: #6c757d;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            transition: all 0.2s;
        }}
        .copy-btn:hover {{
            background: #e9ecef;
            color: #495057;
            border-color: #adb5bd;
        }}
        .copy-btn:active {{
            background: #dee2e6;
        }}
        .copy-btn.copied {{
            background: #d4edda;
            border-color: #c3e6cb;
            color: #155724;
        }}
        .copy-btn-summary {{
            margin-left: 8px;
        }}

        .json-section {{
            margin-top: 30px;
        }}
        .json-section > summary {{
            cursor: pointer;
            padding: 12px;
            background: #f8f9fa;
            border-radius: 4px;
            font-weight: 600;
            user-select: none;
        }}
        .json-section > summary:hover {{
            background: #e9ecef;
        }}
        pre {{
            background: #f8f9fa;
            border: 1px solid #dee2e6;
            border-radius: 4px;
            padding: 20px;
            overflow-x: auto;
            font-size: 12px;
            line-height: 1.5;
            margin-top: 10px;
        }}
    </style>
</head>
<body>
    <div class="container">
        <h1>
            Bedrock Model IDs - Multi-Region
            <span class="badge {'cached' if data.get('cached') else 'fresh'}">
                {'Cached' if data.get('cached') else 'Fresh'}
            </span>
        </h1>

        <div class="stats">
            <div class="stat">
                <div class="stat-label">Regions Queried</div>
                <div class="stat-value">{len(regions)}</div>
            </div>
            <div class="stat">
                <div class="stat-label">Model Names</div>
                <div class="stat-value">{data.get('total_unique_model_names', 0)}</div>
            </div>
            <div class="stat">
                <div class="stat-label">Model IDs</div>
                <div class="stat-value">{data.get('total_unique_model_ids', 0)}</div>
            </div>
            <div class="stat">
                <div class="stat-label">Profiles</div>
                <div class="stat-value">{data.get('total_unique_profiles', 0)}</div>
            </div>
            <div class="stat">
                <div class="stat-label">Cache TTL</div>
                <div class="stat-value">{data.get('cache_ttl_hours', 0)}h</div>
            </div>
        </div>

        <h2>Regions Overview</h2>
        <div class="regions-grid">
            {region_cards_html}
        </div>

        <h2>Models by Name</h2>
        <div class="models-list">
            {models_list_html}
        </div>

        <details class="json-section">
            <summary>View Full JSON Response</summary>
            <pre>{json_str}</pre>
        </details>
    </div>

    <script>
        function copyToClipboard(text) {{
            navigator.clipboard.writeText(text).then(function() {{
                // Find the button that was clicked
                const buttons = document.querySelectorAll('.copy-btn');
                buttons.forEach(btn => {{
                    const onclick = btn.getAttribute('onclick');
                    if (onclick && onclick.includes(text)) {{
                        // Show copied feedback
                        btn.classList.add('copied');
                        const originalHTML = btn.innerHTML;
                        btn.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"></polyline></svg>';

                        // Reset after 2 seconds
                        setTimeout(() => {{
                            btn.classList.remove('copied');
                            btn.innerHTML = originalHTML;
                        }}, 2000);
                    }}
                }});
            }}).catch(function(err) {{
                console.error('Failed to copy:', err);
                alert('Failed to copy to clipboard');
            }});
        }}
    </script>
</body>
</html>"""


def get_headers(event, content_type):
    """Return appropriate headers."""
    return {
        'Content-Type': content_type,
        'Access-Control-Allow-Origin': '*',
        'Access-Control-Allow-Headers': 'Content-Type',
        'Access-Control-Allow-Methods': 'GET, OPTIONS'
    }
