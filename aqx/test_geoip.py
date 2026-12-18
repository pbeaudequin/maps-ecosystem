from unittest import TestCase
from unittest.mock import MagicMock, patch
import geoip


class GeoIPTest(TestCase):
    def test_country_region_city_are_local_and_missing_fields_are_explicit(self):
        reader=MagicMock()
        reader.get.side_effect=[{'country':{'names':{'fr':'France','en':'France'}},
                                 'subdivisions':[{'names':{'fr':'Provence-Alpes-Côte d’Azur'}}],
                                 'city':{'names':{'en':'Nice'}}},None]
        with patch.object(geoip.maxminddb,'open_database') as database:
            database.return_value.__enter__.return_value=reader
            result=geoip.lookup_many(['8.8.8.8','9.9.9.9','127.0.0.1',None])
            self.assertIn('France · Provence-Alpes-Côte d’Azur · Nice',result.values())
            self.assertIn('Localisation inconnue',result.values())
            self.assertEqual(result['127.0.0.1'],'Adresse locale / réservée')
            self.assertEqual(result[None],'—')
            self.assertEqual(reader.get.call_count,2)

    def test_no_database_access_for_private_invalid_or_absent_ips(self):
        with patch.object(geoip.maxminddb,'open_database') as database:
            result=geoip.lookup_many(['192.0.2.1','fd00::1','bad',None])
            database.assert_not_called()
            self.assertEqual(result['bad'],'IP invalide')

    def test_missing_database_does_not_break_admin(self):
        with patch.object(geoip.maxminddb,'open_database',side_effect=FileNotFoundError):
            self.assertEqual(geoip.lookup_many(['1.1.1.1'])['1.1.1.1'],'Localisation indisponible')
