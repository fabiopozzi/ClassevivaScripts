import json
import os
import requests
import re
from dotenv import dotenv_values


class Session:
    base_url = "https://web.spaggiari.eu/rest/v1"
    login_url = base_url + "/auth/login/"
    timeout = 30
    web_url = "https://web.spaggiari.eu"
    # cartella "circolari" accanto allo script, con una sottocartella per anno
    download_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "circolari")
    tipologie = ("Circolare", "Scuola/famiglia")
    # header per il sito classico: None toglie quelli dell'app dalla richiesta
    web_headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/115.0",
        "Content-Type": None,
        "z-dev-apikey": None,
    }

    def __init__(self, username: str = None, password: str = None):
        self.logged_in  = False
        self.first_name = None
        self.last_name  = None
        self.id         = None
        self.lista_circolari = None
        self.url_bacheca = None

        self.username = username
        self.password = password
        self.token    = None
        self.phpsessid = None

        self.session = requests.Session()

        self.session.headers["User-Agent"] = "CVVS/std/4.2.3 Android/12"
        self.session.headers["z-dev-apikey"] = "Tg1NWEwNGIgIC0K"
        self.session.headers["Content-Type"] = "application/json"

    def login_php(self):
        url_login_php = "https://web.spaggiari.eu/auth-p7/app/default/AuthApi4.php?a=aLoginPwd"
        dati_raw = f"cid=&uid={self.username}&pwd={self.password}&pin=&target="
        r = self.session.post(
            url=url_login_php,
            data=dati_raw,
            headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
            timeout=self.timeout
            )
        #print(r.json())
        # cerca il cookie di sessione per nome: l'ordine in cui il server
        # restituisce i cookie non e' garantito
        self.phpsessid = next(
            (c.value for c in self.session.cookies if c.name == "PHPSESSID"), None
        )
        if self.phpsessid is None:
            print("login al sito classico fallito: PHPSESSID non ricevuto")
            return False
        return True


    def login(self):
        """
        Login to Classe Viva API
        :param username: Classe Viva username or email
        :param password: Classe Viva password
        :type username: str
        :type password: str
        :return: ID, first name and last name
        :rtype: dict
        """

        r = self.session.post(
            url=self.login_url,
            json={
                "uid" : self.username,
                "pass": self.password,
            },
            timeout=self.timeout
        ).json()

        if 'authentication failed' in r.get('error', ''):
            print(r['error'])
            return False
            #raise AuthenticationFailedError()

        self.logged_in  = True
        self.first_name = r['firstName']
        self.last_name  = r['lastName']
        self.token      = r['token']
        self.tokenAP    = r['tokenAP']
        self.ident      = r['ident']
        self.id         = re.sub(r"\D", "", r['ident'])
        return True

    def imposta_colloquio(self, data, num_ora, ora_inizio, ora_fine):
        # header del sito classico, diversi da quelli dell'app usati per le API REST:
        # valgono solo per questa richiesta, non per tutta la sessione
        headers = {
            "host": "web.spaggiari.eu",
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/115.0",
            "accept": "*/*",
            "accept-language": "en-US,en;q=0.5",
            "accept-encoding": "gzip, deflate, br",
            "Content-Type": "application/x-www-form-urlencoded",
            "referer": "https://web.spaggiari.eu/cvv/app/default/gioprof_colloqui.php",
            "cookie": f"webrole=userdoc; webidentity={self.ident}; PHPSESSID={self.phpsessid}",
        }

        dati = {
                'action': 'confpopupdoc',
                'ora': num_ora,
                'luogo': 'sede centrale',
                'evento_data': data,
                'genitori': 4,
                'ora_prec': num_ora, # da capire
                'data_prec': data, # da capire
                'autore_id': self.ident,
                'ora_ini': ora_inizio,
                'ora_fin': ora_fine,
                'checkboxall': 'false'
                }
        url_colloquio = "https://web.spaggiari.eu/cvv/app/default/gioprof_colloqui.php"
        r = self.session.post(
            url=url_colloquio,
            data=dati,
            headers=headers,
            timeout=self.timeout
        )
        print(r)
        return True

    def circolari(self, verbose=False):
        """
        Legge dalla bacheca del sito classico (serve login_php) le comunicazioni
        delle tipologie in self.tipologie, comprese quelle scadute.
        L'API /rest/v1/teachers/{id}/noticeboard restituisce un elenco vuoto.
        """
        r = self.session.get(
            url=self.web_url + "/scp/app/default/bacheca.php",
            headers=self.web_headers,
            timeout=self.timeout
        )
        r.raise_for_status()
        # la pagina contiene l'indirizzo dell'API, con l'id dell'utente
        m = re.search(r'"rest_path":("[^"]+")', r.text)
        if m is None:
            raise RuntimeError("indirizzo dell'API non trovato nella pagina della bacheca")
        self.url_bacheca = self.web_url + json.loads(m.group(1))

        r = self.session.get(
            url=self.url_bacheca + "/communications",
            headers=self.web_headers,
            timeout=self.timeout
        )
        r.raise_for_status()
        self.lista_circolari = [
            c for c in r.json()['communications']
            if c['tipologia_desc'] in self.tipologie
        ]

        if verbose:
            for c in self.lista_circolari:
                print(f"{c['pubblicazione'].split(' ')[0]} - {c['id']} - {c['titolo']}")

    def download_circolare(self, circolare):
        """
        Scarica gli allegati non ancora presenti in download_path/<anno scolastico>/
        :return: numero di allegati scaricati e numero di errori
        :rtype: tuple
        """
        cartella = os.path.join(self.download_path, str(int(circolare['anno_scol'])))
        os.makedirs(cartella, exist_ok=True)
        scaricati = errori = 0

        # il campo manca nelle comunicazioni senza allegati
        allegati = circolare.get('attachment') or []
        if len(allegati) != int(circolare.get('n_allegati') or 0):
            print(f"ERRORE {circolare['titolo']}: elenco degli allegati incompleto")
            errori += 1

        for allegato in allegati:
            # il nome arriva dal server: tieni solo il nome del file, cosi' un
            # nome tipo ../../altro.pdf non puo' scrivere fuori dalla cartella.
            # Gli id davanti distinguono allegati diversi con lo stesso nome
            nome = os.path.basename(allegato['descrizione'] or "") or "allegato"
            nome_file = f"{int(circolare['id'])}_{int(allegato['id'])}_{nome}"
            filepath = os.path.join(cartella, nome_file)
            if os.path.exists(filepath):
                continue

            url_allegato = (f"{self.url_bacheca}/attachments/{circolare['anno_scol']}"
                            f"/{circolare['id']}/{allegato['id']}")
            try:
                r = self.session.get(
                    url=url_allegato,
                    headers=self.web_headers,
                    timeout=self.timeout
                )
                r.raise_for_status()
                # le pagine di errore o di login non hanno questo header
                if not r.headers.get("Content-Disposition", "").startswith("attachment"):
                    raise ValueError("la risposta non e' un allegato")
                if not r.content:
                    raise ValueError("allegato vuoto")

                # scrive su un file temporaneo: un'interruzione a meta' non lascia
                # un file incompleto che sembrerebbe gia' scaricato
                with open(filepath + ".part", "wb") as f:
                    f.write(r.content)
                os.replace(filepath + ".part", filepath)
            except (requests.RequestException, ValueError, OSError) as e:
                print(f"ERRORE {circolare['titolo']} - {nome}: {e}")
                errori += 1
                continue

            print(f"Scaricato: {circolare['titolo']} - {nome}")
            scaricati += 1

        return scaricati, errori


def main():
    config = dotenv_values()
    s = Session(username=config['USERNAME'], password=config['PASSWORD'])
    if not s.login():
        return 1
    if not s.login_php():
        return 1
    #s.imposta_colloquio('2026-10-30', 3, '10:00', '10:40')
    #s.imposta_colloquio('2026-12-04', 3, '10:00', '10:40')
    #s.imposta_colloquio('2026-12-11', 3, '10:00', '10:40')
    #s.imposta_colloquio('2026-12-18', 3, '10:00', '10:40')

    s.circolari()
    if not s.lista_circolari:
        print("nessuna circolare trovata: la bacheca potrebbe essere cambiata")
        return 1

    scaricati = errori = 0
    for c in s.lista_circolari:
        n, e = s.download_circolare(c)
        scaricati += n
        errori += e
    print(f"{len(s.lista_circolari)} comunicazioni, {scaricati} allegati scaricati, {errori} errori")
    return 1 if errori else 0


if __name__ == "__main__":
    raise SystemExit(main())
