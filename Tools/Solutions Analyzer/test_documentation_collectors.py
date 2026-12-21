import unittest
from unittest.mock import Mock, patch

import collect_asim_fields as asim
import collect_table_info as tables


class DocumentationCollectorsTests(unittest.TestCase):
    def test_learn_fetch_url_and_display_url(self):
        display, fetch = asim.get_doc_urls('normalization-schema-authentication.md', asim.LEARN_BASE_URL)
        self.assertEqual(display, f'{asim.LEARN_BASE_URL}/normalization-schema-authentication')
        self.assertEqual(fetch, f'{display}?accept=text/markdown')

    def test_local_and_raw_sources_are_preserved(self):
        base = 'https://raw.githubusercontent.com/example/docs/main'
        self.assertEqual(asim.get_doc_urls('schema.md', base), (f'{base}/schema.md', f'{base}/schema.md'))
        display, fetch = asim.get_doc_urls('schema.md', 'local-docs')
        self.assertEqual(display, fetch)
        self.assertTrue(display.endswith('schema.md'))

    def test_current_schema_catalog(self):
        content = """## Activity/Event Schemas
| Schema | Schema Name for Tests | Version | Status |
| --- | --- | --- | --- |
| [DNS Activity](normalization-schema-dns) | `Dns` | 1.0.0 | GA |
| [Network Session](normalization-schema) | `NetworkSession` | 1.0.0 | GA |
## Entity Schemas
| Schema | Schema Name for Tests | Version | Status |
| --- | --- | --- | --- |
| [Asset Entity](normalization-schema-asset) | `AssetEntity` | 1.0.0 | GA |
"""
        with patch.object(asim, 'fetch_content', return_value=content):
            schemas = asim.fetch_schema_list(asim.LEARN_BASE_URL)
        self.assertEqual(set(schemas), {'Dns', 'NetworkSession', 'AssetEntity'})
        self.assertEqual(schemas['Dns'].version, '1.0.0')
        self.assertEqual(schemas['Dns'].status, 'GA')
        self.assertEqual(schemas['NetworkSession'].doc_file, 'normalization-schema-network.md')
        self.assertEqual(schemas['AssetEntity'].schema_type, 'entity')

    def test_legacy_schema_catalog(self):
        content = '| [Authentication Event](normalization-schema-authentication.md) | 0.1.3 | Public preview |'
        with patch.object(asim, 'fetch_content', return_value=content):
            schemas = asim.fetch_schema_list(asim.LEARN_BASE_URL)
        self.assertEqual(schemas['Authentication'].version, '0.1.3')
        self.assertEqual(schemas['Authentication'].status, 'Public preview')

    def test_invalid_schema_row_is_reported(self):
        content = '| [DNS Activity](normalization-schema-dns) | `Invalid Name` | 1.0.0 | GA |'
        with patch.object(asim, 'fetch_content', return_value=content):
            with self.assertRaisesRegex(ValueError, 'Invalid ASIM schema name'):
                asim.fetch_schema_list(asim.LEARN_BASE_URL)

    def test_entity_labels_with_both_cases(self):
        content = '[The Device entity](normalization-entity-device) [User Entity](normalization-entity-user.md)'
        with patch.object(asim, 'fetch_content', return_value=content):
            entities = asim.fetch_entity_list(asim.LEARN_BASE_URL)
        self.assertEqual(set(entities), {'Device', 'User'})
        self.assertEqual(entities['Device'].doc_file, 'normalization-entity-device.md')

    def test_extensionless_common_field_reference(self):
        for link in ['normalization-common-fields#eventuid', 'normalization-common-fields.md#eventuid']:
            with self.subTest(link=link):
                fields = asim.parse_schema_fields(f'- [EventUid]({link})', 'Authentication', {}, 'schema')
                self.assertEqual(fields['EventUid'].source, 'CommonFieldsRef')

    def test_plain_alias_targets_without_examples_or_conditions(self):
        descriptions = {
            'Alias to the ProcessNameExample: `C:\\Windows\\System32\\rundll32.exe`': 'ProcessName',
            'Alias to SrcIpAddr, or to TargetIpAddr if SrcIpAddr is not provided.': 'SrcIpAddr|TargetIpAddr',
            'Alias to either TargetAppName, TargetUrl, or TargetHostname, whichever describes the target.':
                'TargetAppName|TargetUrl|TargetHostname',
            'This field may alias the TargetDvcId, TargetHostname, or TargetIpAddr fields. Example: `1.2.3.4`':
                'TargetDvcId|TargetHostname|TargetIpAddr',
            'Alias for SrcHostname': 'SrcHostname',
            'Alias to [TargetAppName](#targetappname).': 'TargetAppName',
            'Alias to the best available Target File hash.': '',
            'Alias to the available Hash field.': '',
        }
        for description, expected in descriptions.items():
            with self.subTest(description=description):
                self.assertEqual(asim.extract_aliased_field(description)[0], expected)

    def test_sentinel_matrix_escapes_and_empty_cells(self):
        content = r"""| Table | Connectors | Supports DCR | Lake-only ingestion supported |
| --- | --- | --- | --- |
| ABNORMAL\_CASES\_CL | Connector | Yes | Yes |
| [DeviceEvents](/azure/azure-monitor/reference/tables/deviceevents) | | No | Yes |
| BlankDcr_CL | Connector | | No |
| union Foo, Bar | Connector | Yes | Yes |
"""
        result = tables.parse_sentinel_tables_connectors(content)
        self.assertEqual(set(result), {'ABNORMAL_CASES_CL', 'DeviceEvents', 'BlankDcr_CL'})
        self.assertEqual(result['ABNORMAL_CASES_CL']['lake_only_supported'], 'Yes')
        self.assertEqual(result['DeviceEvents']['supports_transformations_sentinel'], 'No')
        self.assertEqual(result['DeviceEvents']['lake_only_supported'], 'Yes')
        self.assertEqual(result['BlankDcr_CL']['supports_transformations_sentinel'], '')
        self.assertEqual(result['BlankDcr_CL']['lake_only_supported'], 'No')

    def test_published_azure_monitor_category_links_and_categories(self):
        content = """### Applications
- [AppEvents](tables/appevents)
### Audit
- [AppEvents](tables/appevents)
- [LegacyTable](./tables/legacytable.md)
"""
        result = tables.parse_azure_monitor_tables_category(content)
        self.assertEqual(set(result), {'AppEvents', 'LegacyTable'})
        self.assertEqual(result['AppEvents'].category, 'Applications, Audit')
        self.assertEqual(
            result['AppEvents'].azure_monitor_doc_link,
            f'{tables.AZURE_MONITOR_TABLE_REF_BASE}appevents',
        )

    def test_published_azure_monitor_feature_matrix_preserves_blanks(self):
        content = """| Table | Basic | Aux | DCR | API |
| --- | --- | --- | --- | --- |
| [AppEvents](tables/appevents) | ![Basic](media/basic.svg) |  | ![DCR](media/dcr.svg) | ✅ |
| [NoFeatures](tables/nofeatures) |  |  |  |  |
"""
        result = tables.parse_tables_features(content)
        self.assertEqual(result['AppEvents'], {
            'basic_logs': 'Yes',
            'auxiliary': 'No',
            'transformations': 'Yes',
            'search_jobs': '',
            'ingestion_api': 'Yes',
        })
        self.assertTrue(all(result['NoFeatures'][key] == 'No' for key in (
            'basic_logs', 'auxiliary', 'transformations', 'ingestion_api'
        )))

    def test_published_table_detail_uses_markdown_endpoint(self):
        content = """---
description: Reference for AppEvents.
---
# Azure Monitor Logs reference - AppEvents
## Table attributes
| Attribute | Value |
| --- | --- |
| **Resource types** | microsoft.insights/components |
| **Categories** | Applications, Audit |
| **Solutions** | LogManagement |
| **Basic** table support | Yes |
| **DCR workspace transformation** support | No |
"""
        expected_url = f'{tables.AZURE_MONITOR_TABLE_REF_BASE}appevents?accept=text/markdown'
        with patch.object(tables, 'fetch_content', return_value=content) as fetch:
            result = tables.fetch_table_details('AppEvents')
        fetch.assert_called_once_with(expected_url, verbose=False)
        self.assertEqual(result['description'], 'Reference for AppEvents.')
        self.assertEqual(result['categories'], 'Applications, Audit')
        self.assertEqual(result['resource_types'], 'microsoft.insights/components')
        self.assertEqual(result['basic_log'], 'Yes')
        self.assertEqual(result['ingestion_transformation'], 'No')

    def test_published_markdown_schema_preserves_types_and_escaped_names(self):
        content = r"""| Column name | Data type | Description |
| --- | --- | --- |
| `_BilledSize` | `real` | Record size |

| `ActionType` | `string` | Action with [details](details-page) and escaped \| pipe |
"""
        result = tables.parse_table_columns_markdown(content)
        self.assertEqual(result, [
            {
                'column_name': '_BilledSize',
                'column_type': 'real',
                'description': 'Record size',
            },
            {
                'column_name': 'ActionType',
                'column_type': 'string',
                'description': 'Action with details and escaped | pipe',
            },
        ])

    def test_learn_schema_fetch_uses_published_markdown(self):
        content = """| Column | Type | Description |
| --- | --- | --- |
| TimeGenerated | datetime | Event time |
"""
        with patch.object(tables, 'fetch_content', return_value=content) as fetch:
            result = tables.fetch_table_columns(
                'Example', f'{tables.AZURE_MONITOR_TABLE_REF_BASE}example'
            )
        fetch.assert_called_once_with(
            f'{tables.AZURE_MONITOR_TABLE_REF_BASE}example?accept=text/markdown',
            verbose=False,
        )
        self.assertEqual(result[0]['column_type'], 'datetime')

    def test_xdr_published_links(self):
        content = """| Table name | Description |
| --- | --- |
| **[DeviceEvents](advanced-hunting-deviceevents-table)** | Security events |
"""
        result = tables.parse_defender_xdr_schema(content)
        self.assertTrue(result['DeviceEvents'].source_defender_xdr)
        self.assertEqual(result['DeviceEvents'].defender_xdr_doc_link,
                         'https://learn.microsoft.com/en-us/defender-xdr/advanced-hunting-deviceevents-table')

    def test_html_is_not_cached_as_markdown(self):
        for collector in [asim, tables]:
            with self.subTest(collector=collector.__name__):
                response = Mock(headers={'Content-Type': 'text/html'}, text='<html>Not Markdown</html>')
                with patch.object(collector, 'read_from_cache', return_value=None), \
                     patch.object(collector, 'requests') as requests, \
                     patch.object(collector, 'write_to_cache') as write:
                    requests.get.return_value = response
                    with self.assertRaisesRegex(ValueError, 'Expected Markdown'):
                        collector.fetch_content('https://learn.microsoft.com/example?accept=text/markdown')
                    write.assert_not_called()


if __name__ == '__main__':
    unittest.main()
