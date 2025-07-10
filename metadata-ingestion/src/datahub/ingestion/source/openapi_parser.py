import json
import logging
import re
from typing import Any, Dict, Generator, List, Optional, Tuple, Union

import requests
import yaml
from requests.auth import HTTPBasicAuth

from datahub.metadata.com.linkedin.pegasus2avro.schema import (
    OtherSchemaClass,
    SchemaField,
    SchemaMetadata,
)
from datahub.metadata.schema_classes import (
    RecordTypeClass,
    SchemaFieldDataTypeClass,
    StringTypeClass,
)

logger = logging.getLogger(__name__)


def flatten(d: dict, prefix: str = "") -> Generator:
    for k, v in d.items():
        if isinstance(v, dict):
            # First yield the parent field
            yield f"{prefix}.{k}".strip(".")
            # Then yield all nested fields
            yield from flatten(v, f"{prefix}.{k}")
        else:
            yield f"{prefix}.{k}".strip(".")  # Use dot instead of hyphen


def flatten2list(d: dict) -> list:
    """
    This function explodes dictionary keys such as:
        d = {"first":
            {"second_a": 3, "second_b": 4},
         "another": 2,
         "anotherone": {"third_a": {"last": 3}}
         }

    yields:

        ["first.second_a",
         "first.second_b",
         "another",
         "anotherone.third_a.last"
         ]
    """
    fl_l = list(flatten(d))
    return fl_l


def request_call(
    url: str,
    token: Optional[str] = None,
    username: Optional[str] = None,
    password: Optional[str] = None,
    proxies: Optional[dict] = None,
    verify_ssl: bool = True,
) -> requests.Response:
    headers = {"accept": "application/json"}
    if username is not None and password is not None:
        return requests.get(
            url,
            headers=headers,
            auth=HTTPBasicAuth(username, password),
            verify=verify_ssl,
        )
    elif token is not None:
        headers["Authorization"] = f"{token}"
        return requests.get(url, proxies=proxies, headers=headers, verify=verify_ssl)
    else:
        return requests.get(url, headers=headers, verify=verify_ssl)


def get_swag_json(
    url: str,
    token: Optional[str] = None,
    username: Optional[str] = None,
    password: Optional[str] = None,
    swagger_file: str = "",
    proxies: Optional[dict] = None,
    verify_ssl: bool = True,
) -> Dict:
    tot_url = url + swagger_file
    response = request_call(
        url=tot_url,
        token=token,
        username=username,
        password=password,
        proxies=proxies,
        verify_ssl=verify_ssl,
    )

    if response.status_code != 200:
        raise Exception(f"Unable to retrieve {tot_url}, error {response.status_code}")
    try:
        dict_data = json.loads(response.content)
    except json.JSONDecodeError:  # it's not a JSON!
        dict_data = yaml.safe_load(response.content)
    return dict_data


def get_url_basepath(sw_dict: dict) -> str:
    if "basePath" in sw_dict:
        return sw_dict["basePath"]
    if "servers" in sw_dict:
        # When the API path doesn't match the OAS path
        return sw_dict["servers"][0]["url"]

    return ""


def check_sw_version(sw_dict: dict) -> None:
    if "swagger" in sw_dict:
        v_split = sw_dict["swagger"].split(".")
    else:
        v_split = sw_dict["openapi"].split(".")

    version = [int(v) for v in v_split]

    if version[0] == 3 and version[1] > 0:
        logger.warning(
            "This plugin has not been fully tested with Swagger version >3.0"
        )


def get_endpoints(sw_dict: dict) -> dict:
    """
    Get all the URLs, together with their description and the tags
    """
    url_details = {}

    check_sw_version(sw_dict)

    for p_k, p_o in sw_dict["paths"].items():
        for method, method_spec in p_o.items():
            # skip non-method keys like "parameters"
            if method.lower() not in [
                "get",
                "post",
                "put",
                "delete",
                "patch",
                "options",
                "head",
            ]:
                continue

            responses = method_spec.get("responses", {})
            base_res = responses.get("200") or responses.get(200)
            if not base_res:
                # if there is no 200 response, we skip this method
                continue

            # if the description is not present, we will use the summary
            # if both are not present, we will use an empty string
            desc = method_spec.get("description") or method_spec.get("summary", "")

            # if the tags are not present, we will use an empty list
            tags = method_spec.get("tags", [])

            url_details[p_k] = {
                "description": desc,
                "tags": tags,
                "method": method.upper(),
            }

            example_data = check_for_api_example_data(base_res, p_k, sw_dict)
            if example_data:
                url_details[p_k]["data"] = example_data

            # checking whether there are defined parameters to execute the call...
            if "parameters" in p_o[method]:
                url_details[p_k]["parameters"] = p_o[method]["parameters"]

    return dict(sorted(url_details.items()))


def resolve_schema_reference(ref_path: str, sw_dict: dict) -> Optional[dict]:
    """
    Resolve a schema reference, handling both internal and external references.
    Supports both OpenAPI 3.x (components.schemas) and Swagger 2.0 (definitions).
    """
    if not ref_path:
        return None

    # Handle external references (http/https)
    if ref_path.startswith(("http://", "https://")):
        try:
            import requests

            response = requests.get(ref_path, timeout=10)
            if response.status_code == 200:
                return response.json()
        except Exception as e:
            logger.warning(f"Failed to fetch external schema reference {ref_path}: {e}")
        return None

    # Handle internal references
    if ref_path.startswith("#/"):
        # Remove the leading "#/"
        path_parts = ref_path[2:].split("/")

        # Navigate to the referenced object
        obj = sw_dict
        for part in path_parts:
            if part in obj:
                obj = obj[part]
            else:
                logger.warning(f"Schema reference not found: {ref_path}")
                return None
        return obj

    # Handle relative references (less common)
    logger.warning(f"Unsupported schema reference format: {ref_path}")
    return None


def _handle_schema_reference(
    schema_obj: dict, sw_dict: dict
) -> Tuple[List[str], Dict[str, str]]:
    """
    Handle $ref references in schema objects.

    Resolves schema references (both internal #/components/schemas/ and external URLs)
    and recursively extracts fields and descriptions from the referenced schema.

    Args:
        schema_obj: Schema object containing $ref
        sw_dict: Full swagger/OpenAPI dictionary for reference resolution

    Returns:
        Tuple of (fields, descriptions) from the referenced schema
    """
    logger.debug(f"Handling schema reference: {schema_obj.get('$ref', 'unknown')}")
    resolved_schema = resolve_schema_reference(schema_obj["$ref"], sw_dict)
    if resolved_schema:
        logger.debug(
            "Successfully resolved schema reference, extracting fields and descriptions"
        )
        return extract_fields_and_descriptions_from_schema(resolved_schema, sw_dict)
    logger.debug(
        f"Failed to resolve schema reference: {schema_obj.get('$ref', 'unknown')}"
    )
    return [], {}


def _handle_schema_inheritance(
    schema_obj: dict, sw_dict: dict, inheritance_type: str
) -> Tuple[List[str], Dict[str, str]]:
    """
    Handle schema inheritance (allOf, oneOf, anyOf).

    - allOf: Merges all schemas (combines fields and descriptions)
    - oneOf/anyOf: Chooses the first valid schema with fields

    Args:
        schema_obj: Schema object containing inheritance keywords
        sw_dict: Full swagger/OpenAPI dictionary for reference resolution
        inheritance_type: Type of inheritance ("allOf", "oneOf", or "anyOf")

    Returns:
        Tuple of (fields, descriptions) from the inherited schemas
    """
    logger.debug(
        f"Handling schema inheritance: {inheritance_type} with {len(schema_obj[inheritance_type])} schemas"
    )
    fields = []
    descriptions = {}

    for i, sub_schema in enumerate(schema_obj[inheritance_type]):
        logger.debug(
            f"Processing {inheritance_type} schema {i + 1}/{len(schema_obj[inheritance_type])}"
        )
        sub_fields, sub_descriptions = extract_fields_and_descriptions_from_schema(
            sub_schema, sw_dict
        )

        if inheritance_type == "allOf":
            # Merge all schemas in allOf
            fields.extend(sub_fields)
            descriptions.update(sub_descriptions)
            logger.debug(f"allOf: Added {len(sub_fields)} fields from schema {i + 1}")
        else:
            # For oneOf/anyOf, choose the first valid schema
            if sub_fields:
                logger.debug(
                    f"{inheritance_type}: Found valid schema with {len(sub_fields)} fields"
                )
                return sub_fields, sub_descriptions

    logger.debug(
        f"{inheritance_type}: Final result - {len(fields)} fields, {len(descriptions)} descriptions"
    )
    return fields, descriptions


def _handle_object_properties(
    schema_obj: dict, sw_dict: dict
) -> Tuple[List[str], Dict[str, str]]:
    """
    Handle object types with properties.

    Extracts fields and descriptions from object properties, handling nested objects
    and propagating descriptions to nested field paths.

    Args:
        schema_obj: Object schema with properties
        sw_dict: Full swagger/OpenAPI dictionary for reference resolution

    Returns:
        Tuple of (fields, descriptions) from object properties
    """
    logger.debug(
        f"Handling object properties: {len(schema_obj['properties'])} properties"
    )
    fields = []
    descriptions = {}

    for prop, prop_schema in schema_obj["properties"].items():
        logger.debug(f"Processing property: {prop}")
        # Extract description for this property
        if "description" in prop_schema:
            descriptions[prop] = prop_schema["description"]
            logger.debug(
                f"Added description for {prop}: {prop_schema['description'][:50]}..."
            )

        subfields, sub_descriptions = extract_fields_and_descriptions_from_schema(
            prop_schema, sw_dict
        )
        if subfields and subfields[0]:  # If subfields exist and are not empty
            for sub in subfields:
                field_path = f"{prop}.{sub}"
                fields.append(field_path)
                # Propagate nested descriptions
                if sub in sub_descriptions:
                    descriptions[field_path] = sub_descriptions[sub]
            logger.debug(f"Added {len(subfields)} nested fields for property {prop}")
        else:
            fields.append(prop)
            logger.debug(f"Added simple field: {prop}")

    logger.debug(
        f"Object properties result: {len(fields)} fields, {len(descriptions)} descriptions"
    )
    return fields, descriptions


def _handle_additional_properties(
    schema_obj: dict, sw_dict: dict
) -> Tuple[List[str], Dict[str, str]]:
    """
    Handle additionalProperties (dynamic properties).

    Extracts fields for schemas that allow additional properties beyond those explicitly defined.
    Supports both boolean (true/false) and schema-based additionalProperties.

    Args:
        schema_obj: Object schema with additionalProperties
        sw_dict: Full swagger/OpenAPI dictionary for reference resolution

    Returns:
        Tuple of (fields, descriptions) for additional properties
    """
    logger.debug("Handling additionalProperties")
    fields = []
    descriptions = {}

    additional_schema = schema_obj["additionalProperties"]
    if isinstance(additional_schema, dict):
        # Extract the type of additional properties
        additional_fields, additional_descriptions = (
            extract_fields_and_descriptions_from_schema(additional_schema, sw_dict)
        )
        if additional_fields:
            fields.append("additionalProperties")
        else:
            fields.append("additionalProperties")
        # Add description if available
        if "description" in additional_schema:
            descriptions["additionalProperties"] = additional_schema["description"]
        logger.debug(
            f"Schema-based additionalProperties: {len(additional_fields)} fields"
        )
    else:
        # additionalProperties: true means any type is allowed
        fields.append("additionalProperties")
        logger.debug("Boolean additionalProperties: true")

    return fields, descriptions


def _handle_pattern_properties(
    schema_obj: dict, sw_dict: dict
) -> Tuple[List[str], Dict[str, str]]:
    """
    Handle patternProperties (regex-based properties).

    Extracts fields for properties that match specific regex patterns.
    Creates field names like "patternProperties[regex_pattern]".

    Args:
        schema_obj: Object schema with patternProperties
        sw_dict: Full swagger/OpenAPI dictionary for reference resolution

    Returns:
        Tuple of (fields, descriptions) for pattern properties
    """
    logger.debug(
        f"Handling patternProperties: {len(schema_obj['patternProperties'])} patterns"
    )
    fields = []
    descriptions = {}

    for pattern, pattern_schema in schema_obj["patternProperties"].items():
        logger.debug(f"Processing pattern: {pattern}")
        pattern_fields, pattern_descriptions = (
            extract_fields_and_descriptions_from_schema(pattern_schema, sw_dict)
        )
        pattern_key = f"patternProperties[{pattern}]"
        if pattern_fields:
            fields.append(pattern_key)
        else:
            fields.append(pattern_key)
        # Add description if available
        if "description" in pattern_schema:
            descriptions[pattern_key] = pattern_schema["description"]
        logger.debug(f"Pattern {pattern}: {len(pattern_fields)} fields")

    return fields, descriptions


def _handle_array_types(
    schema_obj: dict, sw_dict: dict
) -> Tuple[List[str], Dict[str, str]]:
    """
    Handle array types.

    Extracts fields from array items and creates field paths with "[]->" prefix
    to indicate array elements (e.g., "[]->field_name").

    Args:
        schema_obj: Array schema with items
        sw_dict: Full swagger/OpenAPI dictionary for reference resolution

    Returns:
        Tuple of (fields, descriptions) from array items
    """
    logger.debug("Handling array type")
    fields = []
    descriptions = {}

    subfields, sub_descriptions = extract_fields_and_descriptions_from_schema(
        schema_obj["items"], sw_dict
    )
    for sub in subfields:
        if sub:  # Only add if subfield is not empty
            field_path = f"[]->{sub}"
            fields.append(field_path)
            # Propagate nested descriptions
            if sub in sub_descriptions:
                descriptions[field_path] = sub_descriptions[sub]
            logger.debug(f"Added array field: {field_path}")
        else:
            fields.append("[]")
            logger.debug("Added empty array field: []")

    logger.debug(f"Array result: {len(fields)} fields")
    return fields, descriptions


def extract_fields_and_descriptions_from_schema(
    schema_obj: dict, sw_dict: dict
) -> Tuple[List[str], Dict[str, str]]:
    """
    Recursively extract field paths and descriptions from a schema object.
    Handles $ref, objects, arrays, primitives, and schema inheritance.
    Supports both OpenAPI 3.x (components.schemas) and Swagger 2.0 (definitions).
    Returns a tuple of (fields, descriptions).
    """
    logger.debug(
        f"Extracting fields from schema type: {schema_obj.get('type', 'unknown')}"
    )

    # Handle $ref references
    if "$ref" in schema_obj:
        logger.debug("Schema contains $ref, delegating to reference handler")
        return _handle_schema_reference(schema_obj, sw_dict)

    # Handle schema inheritance (allOf, oneOf, anyOf)
    for inheritance_type in ["allOf", "oneOf", "anyOf"]:
        if inheritance_type in schema_obj:
            logger.debug(
                f"Schema contains {inheritance_type}, delegating to inheritance handler"
            )
            return _handle_schema_inheritance(schema_obj, sw_dict, inheritance_type)

    # Handle object types with properties
    if schema_obj.get("type") == "object" and "properties" in schema_obj:
        logger.debug("Schema is object with properties, delegating to object handler")
        fields, descriptions = _handle_object_properties(schema_obj, sw_dict)

        # Handle additionalProperties (dynamic properties)
        if "additionalProperties" in schema_obj:
            logger.debug("Object has additionalProperties, handling them")
            add_fields, add_descriptions = _handle_additional_properties(
                schema_obj, sw_dict
            )
            fields.extend(add_fields)
            descriptions.update(add_descriptions)

        # Handle patternProperties (regex-based properties)
        if "patternProperties" in schema_obj:
            logger.debug("Object has patternProperties, handling them")
            pattern_fields, pattern_descriptions = _handle_pattern_properties(
                schema_obj, sw_dict
            )
            fields.extend(pattern_fields)
            descriptions.update(pattern_descriptions)

        logger.debug(
            f"Object extraction complete: {len(fields)} fields, {len(descriptions)} descriptions"
        )
        return fields, descriptions

    # Handle array types
    elif schema_obj.get("type") == "array" and "items" in schema_obj:
        logger.debug("Schema is array, delegating to array handler")
        return _handle_array_types(schema_obj, sw_dict)

    # Handle primitive types
    else:
        logger.debug("Schema is primitive type, returning empty field")
        # For primitive types, return empty string to indicate leaf field
        return [""], {}


def extract_fields_from_schema(schema_obj: dict, sw_dict: dict) -> List[str]:
    """
    Backward compatibility function that extracts only fields from schema.
    Use extract_fields_and_descriptions_from_schema for both fields and descriptions.
    """
    fields, _ = extract_fields_and_descriptions_from_schema(schema_obj, sw_dict)
    return fields


def _build_example_from_ref(schema_obj: dict, sw_dict: dict) -> Union[dict, list, Any]:
    """
    Build example from schema reference.

    Resolves $ref references and recursively builds examples from the referenced schema.

    Args:
        schema_obj: Schema object containing $ref
        sw_dict: Full swagger/OpenAPI dictionary for reference resolution

    Returns:
        Example data from the referenced schema
    """
    logger.debug(
        f"Building example from reference: {schema_obj.get('$ref', 'unknown')}"
    )
    resolved_schema = resolve_schema_reference(schema_obj["$ref"], sw_dict)
    if resolved_schema:
        logger.debug(
            "Successfully resolved reference, building example from resolved schema"
        )
        return build_example_from_schema(resolved_schema, sw_dict)
    logger.debug("Failed to resolve reference, returning empty dict")
    return {}


def _build_example_from_inheritance(
    schema_obj: dict, sw_dict: dict, inheritance_type: str
) -> Union[dict, list, Any]:
    """
    Build example from schema inheritance (allOf, oneOf, anyOf).

    - allOf: Merges examples from all schemas
    - oneOf/anyOf: Chooses the first valid example

    Args:
        schema_obj: Schema object with inheritance keywords
        sw_dict: Full swagger/OpenAPI dictionary for reference resolution
        inheritance_type: Type of inheritance ("allOf", "oneOf", or "anyOf")

    Returns:
        Example data from inherited schemas
    """
    logger.debug(f"Building example from {inheritance_type} inheritance")
    if inheritance_type == "allOf":
        # Merge all schemas in allOf
        example = {}
        for i, sub_schema in enumerate(schema_obj["allOf"]):
            logger.debug(f"Processing allOf schema {i + 1}/{len(schema_obj['allOf'])}")
            sub_example = build_example_from_schema(sub_schema, sw_dict)
            # Only update if sub_example is a dict
            if isinstance(sub_example, dict):
                example.update(sub_example)
                logger.debug(
                    f"Updated example with {len(sub_example)} keys from schema {i + 1}"
                )
        return example
    else:
        # For oneOf/anyOf, choose the first valid schema
        for i, sub_schema in enumerate(schema_obj[inheritance_type]):
            logger.debug(
                f"Trying {inheritance_type} schema {i + 1}/{len(schema_obj[inheritance_type])}"
            )
            sub_example = build_example_from_schema(sub_schema, sw_dict)
            if sub_example:
                logger.debug(
                    f"Found valid example in {inheritance_type} schema {i + 1}"
                )
                return sub_example
        logger.debug(f"No valid example found in {inheritance_type} schemas")
        return {}


def _build_example_from_object(
    schema_obj: dict, sw_dict: dict
) -> Union[dict, list, Any]:
    """
    Build example from object schema with properties.

    Extracts examples from object properties, handling nested objects,
    additionalProperties, and patternProperties.

    Args:
        schema_obj: Object schema with properties
        sw_dict: Full swagger/OpenAPI dictionary for reference resolution

    Returns:
        Example data from object properties
    """
    logger.debug(
        f"Building example from object with {len(schema_obj['properties'])} properties"
    )
    example = {}

    # Handle regular properties
    for prop, prop_schema in schema_obj["properties"].items():
        logger.debug(f"Processing property: {prop}")
        # Prefer 'example', then 'examples', then 'default'
        if "example" in prop_schema:
            example[prop] = prop_schema["example"]
            logger.debug(f"Using example for {prop}: {prop_schema['example']}")
        elif "examples" in prop_schema and isinstance(prop_schema["examples"], list):
            example[prop] = prop_schema["examples"][0]
            logger.debug(
                f"Using first example for {prop}: {prop_schema['examples'][0]}"
            )
        elif "default" in prop_schema:
            example[prop] = prop_schema["default"]
            logger.debug(f"Using default for {prop}: {prop_schema['default']}")
        else:
            # Recursively build example for nested objects
            if prop_schema.get("type") == "object":
                logger.debug(f"Building nested example for object property: {prop}")
                example[prop] = build_example_from_schema(prop_schema, sw_dict)
            else:
                example[prop] = None
                logger.debug(f"Setting {prop} to None (no example/default)")

    # Handle additionalProperties (dynamic properties)
    if "additionalProperties" in schema_obj:
        logger.debug("Handling additionalProperties")
        additional_schema = schema_obj["additionalProperties"]
        if isinstance(additional_schema, dict):
            # Build example for additional properties
            additional_example = build_example_from_schema(additional_schema, sw_dict)
            example["additionalProperty1"] = additional_example
            logger.debug("Added additionalProperty1 example")
        else:
            # additionalProperties: true means any type is allowed
            example["additionalProperty1"] = "example_value"
            logger.debug("Added boolean additionalProperty1 example")

    # Handle patternProperties (regex-based properties)
    if "patternProperties" in schema_obj:
        logger.debug(
            f"Handling {len(schema_obj['patternProperties'])} patternProperties"
        )
        for pattern, pattern_schema in schema_obj["patternProperties"].items():
            logger.debug(f"Processing pattern: {pattern}")
            pattern_example = build_example_from_schema(pattern_schema, sw_dict)
            # Use a simple key that matches the pattern
            example_key = f"pattern_{pattern.replace('.*', 'example')}"
            example[example_key] = pattern_example
            logger.debug(f"Added pattern example: {example_key}")

    logger.debug(f"Object example complete: {len(example)} properties")
    return example


def _build_example_from_array(schema_obj: dict, sw_dict: dict) -> Union[list, Any]:
    """
    Build example from array schema.

    Creates an array with one example item from the array's item schema.

    Args:
        schema_obj: Array schema with items
        sw_dict: Full swagger/OpenAPI dictionary for reference resolution

    Returns:
        Example array with one item
    """
    logger.debug("Building example from array schema")
    item_example = build_example_from_schema(schema_obj["items"], sw_dict)
    result = [item_example] if item_example else []
    logger.debug(f"Array example complete: {len(result)} items")
    return result


def _build_example_from_primitive(schema_obj: dict) -> Any:
    """
    Build example from primitive type schema.

    Extracts example, examples, or default values from primitive schemas.

    Args:
        schema_obj: Primitive schema object

    Returns:
        Example value for the primitive type
    """
    logger.debug(
        f"Building example from primitive type: {schema_obj.get('type', 'unknown')}"
    )
    if "example" in schema_obj:
        logger.debug(f"Using example: {schema_obj['example']}")
        return schema_obj["example"]
    elif "examples" in schema_obj and isinstance(schema_obj["examples"], list):
        logger.debug(f"Using first example: {schema_obj['examples'][0]}")
        return schema_obj["examples"][0]
    elif "default" in schema_obj:
        logger.debug(f"Using default: {schema_obj['default']}")
        return schema_obj["default"]
    else:
        logger.debug("No example, examples, or default found, returning None")
        return None


def build_example_from_schema(
    schema_obj: dict, sw_dict: dict
) -> Union[dict, list, Any]:
    """
    Build a sample object from schema examples or defaults.
    Supports both OpenAPI 3.x (components.schemas) and Swagger 2.0 (definitions).
    Handles schema inheritance (allOf, oneOf, anyOf).

    Args:
        schema_obj: Schema object to build example from
        sw_dict: Full swagger/OpenAPI dictionary for reference resolution

    Returns:
        Example data matching the schema structure (dict for objects, list for arrays, Any for primitives)
    """
    logger.debug(
        f"Building example from schema type: {schema_obj.get('type', 'unknown')}"
    )

    # Handle $ref references
    if "$ref" in schema_obj:
        logger.debug("Schema contains $ref, delegating to reference handler")
        return _build_example_from_ref(schema_obj, sw_dict)

    # Handle schema inheritance (allOf, oneOf, anyOf)
    for inheritance_type in ["allOf", "oneOf", "anyOf"]:
        if inheritance_type in schema_obj:
            logger.debug(
                f"Schema contains {inheritance_type}, delegating to inheritance handler"
            )
            return _build_example_from_inheritance(
                schema_obj, sw_dict, inheritance_type
            )

    # Handle object types with properties
    if schema_obj.get("type") == "object" and "properties" in schema_obj:
        logger.debug("Schema is object with properties, delegating to object handler")
        return _build_example_from_object(schema_obj, sw_dict)

    # Handle array types
    elif schema_obj.get("type") == "array" and "items" in schema_obj:
        logger.debug("Schema is array, delegating to array handler")
        return _build_example_from_array(schema_obj, sw_dict)

    # Handle primitive types
    else:
        logger.debug("Schema is primitive type, delegating to primitive handler")
        return _build_example_from_primitive(schema_obj)


def is_schema_sufficient(schema_obj: dict, sw_dict: dict) -> bool:
    """
    Check if a schema provides enough detail to extract meaningful field information.
    Returns True if the schema is detailed enough, False if it's too generic.
    Supports both OpenAPI 3.x (components.schemas) and Swagger 2.0 (definitions).
    Handles schema inheritance (allOf, oneOf, anyOf).
    """
    # Handle $ref references
    if "$ref" in schema_obj:
        resolved_schema = resolve_schema_reference(schema_obj["$ref"], sw_dict)
        if resolved_schema:
            return is_schema_sufficient(resolved_schema, sw_dict)
        return False

    # Handle schema inheritance (allOf, oneOf, anyOf)
    if "allOf" in schema_obj:
        # All schemas in allOf must be sufficient
        for sub_schema in schema_obj["allOf"]:
            if not is_schema_sufficient(sub_schema, sw_dict):
                return False
        return True

    if "oneOf" in schema_obj:
        # At least one schema in oneOf must be sufficient
        for sub_schema in schema_obj["oneOf"]:
            if is_schema_sufficient(sub_schema, sw_dict):
                return True
        return False

    if "anyOf" in schema_obj:
        # At least one schema in anyOf must be sufficient
        for sub_schema in schema_obj["anyOf"]:
            if is_schema_sufficient(sub_schema, sw_dict):
                return True
        return False

    # If it's an object with properties, it's sufficient
    if schema_obj.get("type") == "object" and "properties" in schema_obj:
        return True

    # If it's an array with items, check if items are sufficient
    if schema_obj.get("type") == "array" and "items" in schema_obj:
        return is_schema_sufficient(schema_obj["items"], sw_dict)

    # If it's just a generic object type without properties, it's not sufficient
    if schema_obj.get("type") == "object" and "properties" not in schema_obj:
        return False

    # For primitive types, it's sufficient
    return True


def check_for_api_example_data(
    base_res: dict, key: str, sw_dict: Optional[dict] = None
) -> dict:
    """
    Try to determine if example data is defined for the endpoint, and return it.
    Prefers schema over examples, and falls back to examples if schema is insufficient.
    Handles both OpenAPI 3.x and Swagger 2.0 formats.
    """
    logger.debug(f"Checking for API example data for endpoint: {key}")
    data = {}

    # Handle OpenAPI 3.x format (content.application.json.schema)
    if "content" in base_res:
        logger.debug("Processing OpenAPI 3.x format")
        res_cont = base_res["content"]
        if "application/json" in res_cont:
            # 1. First, try to use the schema if it's detailed enough
            schema = res_cont["application/json"].get("schema")
            if schema and sw_dict is not None and is_schema_sufficient(schema, sw_dict):
                logger.debug("Schema is sufficient, extracting fields and descriptions")
                # Extract fields and descriptions from schema
                schema_fields, schema_descriptions = (
                    extract_fields_and_descriptions_from_schema(schema, sw_dict)
                )
                if schema_fields:
                    # Build example from schema if possible
                    example_from_schema = build_example_from_schema(schema, sw_dict)
                    logger.debug(
                        f"Using schema-based data: {len(schema_fields)} fields, {len(schema_descriptions)} descriptions"
                    )
                    return {
                        "_schema_fields": schema_fields,
                        "_schema_descriptions": schema_descriptions,
                        "_example_data": example_from_schema,
                    }

            # 2. Fallback to response-level examples
            logger.debug(
                "Schema insufficient or unavailable, checking response-level examples"
            )
            ex_field = None
            if "example" in res_cont["application/json"]:
                ex_field = "example"
            elif "examples" in res_cont["application/json"]:
                ex_field = "examples"

            if ex_field:
                if isinstance(res_cont["application/json"][ex_field], dict):
                    data = res_cont["application/json"][ex_field]
                    logger.debug("Using response-level example (dict)")
                elif isinstance(res_cont["application/json"][ex_field], list):
                    # taking the first example
                    data = res_cont["application/json"][ex_field][0]
                    logger.debug("Using response-level example (list, first item)")
            else:
                logger.warning(
                    f"Field in swagger file does not give consistent data --- {key}"
                )
        elif "text/csv" in res_cont:
            data = res_cont["text/csv"]["schema"]
            logger.debug("Using CSV schema")

    # Handle Swagger 2.0 format (schema directly under response)
    elif "schema" in base_res:
        logger.debug("Processing Swagger 2.0 format")
        schema = base_res["schema"]
        if schema and sw_dict is not None and is_schema_sufficient(schema, sw_dict):
            logger.debug("Schema is sufficient, extracting fields and descriptions")
            # Extract fields and descriptions from schema
            schema_fields, schema_descriptions = (
                extract_fields_and_descriptions_from_schema(schema, sw_dict)
            )
            if schema_fields:
                # Build example from schema if possible
                example_from_schema = build_example_from_schema(schema, sw_dict)
                logger.debug(
                    f"Using schema-based data: {len(schema_fields)} fields, {len(schema_descriptions)} descriptions"
                )
                return {
                    "_schema_fields": schema_fields,
                    "_schema_descriptions": schema_descriptions,
                    "_example_data": example_from_schema,
                }

    # Handle legacy examples format
    elif "examples" in base_res:
        data = base_res["examples"]["application/json"]
        logger.debug("Using legacy examples format")

    logger.debug(f"Final result: {len(data)} data items")
    return data


def guessing_url_name(url: str, examples: dict) -> str:
    """
    given a url and dict of extracted data, we try to guess a working URL. Example:
    url2complete = "/advancedcomputersearches/name/{name}/id/{id}"
    extr_data = {"advancedcomputersearches": {'id': 202, 'name': '_unmanaged'}}
    -->> guessed_url = /advancedcomputersearches/name/_unmanaged/id/202'
    """
    url2op = url[1:] if url[0] == "/" else url
    divisions = url2op.split("/")

    # the very first part of the url should stay the same.
    root = url2op.split("{")[0]

    needed_n = [
        a for a in divisions if not a.find("{")
    ]  # search for stuff like "{example}"
    cleaned_needed_n = [
        name[1:-1] for name in needed_n
    ]  # no parenthesis, {example} -> example

    # in the cases when the parameter name is specified, we have to correct the root.
    # in the example, advancedcomputersearches/name/ -> advancedcomputersearches/
    for field in cleaned_needed_n:
        if field in root:
            div_pos = root.find(field)
            if div_pos > 0:
                root = root[: div_pos - 1]  # like "base/field" should become "base"

    if root in examples:
        # if our root is contained in our samples examples...
        ex2use = root
    elif root[:-1] in examples:
        ex2use = root[:-1]
    elif root.replace("/", ".") in examples:
        ex2use = root.replace("/", ".")
    elif root[:-1].replace("/", ".") in examples:
        ex2use = root[:-1].replace("/", ".")
    else:
        return url

    # we got our example! Let's search for the needed parameters...
    guessed_url = url  # just a copy of the original url

    # substituting the parameter's name w the value
    for name, clean_name in zip(needed_n, cleaned_needed_n):
        if clean_name in examples[ex2use]:
            guessed_url = re.sub(name, str(examples[ex2use][clean_name]), guessed_url)

    return guessed_url


def compose_url_attr(raw_url: str, attr_list: list) -> str:
    """
    This function will compose URLs based on attr_list.
    Examples:
    asd = compose_url_attr(raw_url="http://asd.com/{id}/boh/{name}",
                           attr_list=["2", "my"])
    asd == "http://asd.com/2/boh/my"

    asd2 = compose_url_attr(raw_url="http://asd.com/{id}",
                           attr_list=["2",])
    asd2 == "http://asd.com/2"
    """
    splitted = re.split(r"\{[^}]+}", raw_url)
    if splitted[-1] == "":  # it can happen that the last element is empty
        splitted = splitted[:-1]
    composed_url = ""

    for i_s, split in enumerate(splitted):
        try:
            composed_url += split + attr_list[i_s]
        except IndexError:  # we already ended to fill the url
            composed_url += split
    return composed_url


def maybe_theres_simple_id(url: str) -> str:
    dets = re.findall(r"(\{[^}]+})", url)  # searching the fields between parenthesis
    if len(dets) == 0:
        return url
    dets_w_id = [det for det in dets if "id" in det]  # the fields containing "id"
    if len(dets) == len(dets_w_id):
        # if we only have fields containing IDs, we guess to use "1"s
        return compose_url_attr(url, ["1" for _ in dets_w_id])
    else:
        return url


def try_guessing(url: str, examples: dict) -> str:
    """
    We will guess the content of the url string...
    Any non-guessed name will stay as it was (with parenthesis{})
    """
    url_guess = guessing_url_name(url, examples)  # try to fill with known informations
    return maybe_theres_simple_id(url_guess)


def clean_url(url: str) -> str:
    protocols = ["http://", "https://"]
    for prot in protocols:
        if prot in url:
            parts = url.split(prot)
            return prot + parts[1].replace("//", "/")
    raise Exception(f"Unable to understand URL {url}")


def extract_fields(
    response: requests.Response, dataset_name: str
) -> Tuple[List[Any], Dict[Any, Any]]:
    """
    Given a URL, this function will extract the fields contained in the
    response of the call to that URL, supposing that the response is a JSON.

    The list in the output tuple will contain the fields name.
    The dict in the output tuple will contain a sample of data.
    """
    dict_data = json.loads(response.content)
    if isinstance(dict_data, str):
        # no sense
        logger.warning(f"Empty data --- {dataset_name}")
        return [], {}
    elif isinstance(dict_data, list):
        # it's maybe just a list
        if len(dict_data) == 0:
            logger.warning(f"Empty data --- {dataset_name}")
            return [], {}
        # so we take the fields of the first element,
        # if it's a dict
        if isinstance(dict_data[0], dict):
            return flatten2list(dict_data[0]), dict_data[0]
        elif isinstance(dict_data[0], str):
            # this is actually data
            return ["contains_a_string"], {"contains_a_string": dict_data[0]}
        else:
            raise ValueError("unknown format")
    elif not dict_data:  # Handle empty dict case
        return [], {}
    if len(dict_data) > 1:
        # the elements are directly inside the dict
        return flatten2list(dict_data), dict_data
    dst_key = list(dict_data)[0]  # the first and unique key is the dataset's name

    try:
        return flatten2list(dict_data[dst_key]), dict_data[dst_key]
    except AttributeError:
        # if the content is a list, we should treat each element as a dataset.
        # ..but will take the keys of the first element (to be improved)
        if isinstance(dict_data[dst_key], list):
            if len(dict_data[dst_key]) > 0:
                return flatten2list(dict_data[dst_key][0]), dict_data[dst_key][0]
            else:
                return [], {}  # it's empty!
        else:
            logger.warning(f"Unable to get the attributes --- {dataset_name}")
            return [], {}


def get_tok(
    url: str,
    username: str = "",
    password: str = "",
    tok_url: str = "",
    method: str = "post",
    proxies: Optional[dict] = None,
    verify_ssl: bool = True,
) -> str:
    """
    Trying to post username/password to get auth.
    """
    token = ""
    url4req = url + tok_url
    if method == "post":
        # this will make a POST call with username and password
        data = {"username": username, "password": password, "maxDuration": True}
        # url2post = url + "api/authenticate/"
        response = requests.post(url4req, proxies=proxies, json=data, verify=verify_ssl)
        if response.status_code == 200:
            cont = json.loads(response.content)
            if "token" in cont:  # other authentication scheme
                token = cont["token"]
            else:  # works only for bearer authentication scheme
                token = f"Bearer {cont['tokens']['access']}"
    elif method == "get":
        # this will make a GET call with username and password
        response = requests.get(url4req, verify=verify_ssl)
        if response.status_code == 200:
            cont = json.loads(response.content)
            token = cont["token"]
    else:
        raise ValueError(f"Method unrecognised: {method}")
    if token != "":
        return token
    else:
        raise Exception(f"Unable to get a valid token: {response.text}")


def set_metadata(
    dataset_name: str,
    fields: List,
    descriptions: Optional[Dict[str, str]] = None,
    platform: str = "api",
) -> SchemaMetadata:
    canonical_schema: List[SchemaField] = []
    seen_paths = set()

    if descriptions is None:
        descriptions = {}

    # Process all flattened fields
    for field_path in fields:
        parts = field_path.split(".")

        # Add struct/object fields for each ancestor path
        current_path: List[str] = []
        for part in parts[:-1]:
            ancestor_path = ".".join(current_path + [part])
            if ancestor_path not in seen_paths:
                struct_field = SchemaField(
                    fieldPath=ancestor_path,
                    nativeDataType="object",  # OpenAPI term for struct/record
                    type=SchemaFieldDataTypeClass(type=RecordTypeClass()),
                    description=descriptions.get(ancestor_path, ""),
                    recursive=False,
                )
                canonical_schema.append(struct_field)
                seen_paths.add(ancestor_path)
            current_path.append(part)

        # Add the leaf field if not already seen
        if field_path not in seen_paths:
            leaf_field = SchemaField(
                fieldPath=field_path,
                nativeDataType="str",  # Keeping `str` for backwards compatability, ideally this is the correct type
                type=SchemaFieldDataTypeClass(type=StringTypeClass()),
                description=descriptions.get(field_path, ""),
                recursive=False,
            )
            canonical_schema.append(leaf_field)
            seen_paths.add(field_path)

    schema_metadata = SchemaMetadata(
        schemaName=dataset_name,
        platform=f"urn:li:dataPlatform:{platform}",
        version=0,
        hash="",
        platformSchema=OtherSchemaClass(rawSchema=""),
        fields=canonical_schema,
    )
    return schema_metadata
