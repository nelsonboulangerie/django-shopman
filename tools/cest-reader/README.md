# Leitor do CEST

Uma função pequena no Google Cloud, em São Paulo. A rotina semanal da loja a chama; ela baixa a página do Convênio ICMS
142/2018 no CONFAZ e a devolve como veio. Existe porque o CONFAZ não aceita conexão do servidor da loja. Quem confere e
decide se a tabela vale é o `fiscalman`. Sem ela, vale a última tabela que chegou, ou a do pacote.

É fechada: o Google recusa quem não foi convidado, antes de a função rodar. A convidada é a conta de serviço que a loja
já usa no Merchant Center, e o convite vale só para este serviço. A função roda com uma identidade própria, sem papel
nenhum. Nada aqui é segredo.

## Publicar (Cloud Shell, com a conta dona do projeto)

Rode bloco a bloco. Se um falhar, pare nele.

**1. O projeto e os nomes.** A convidada mora em outro projeto, o do Marketing. Nada aqui mexe nele.

```bash
export PROJECT=nelbo-25-06 REGION=southamerica-east1 SERVICE=cest-reader
export URL=https://cest-reader-1079055776755.southamerica-east1.run.app
gcloud config set project $PROJECT
export CALLER=shopman-merchant@nelson-shopman-marketing.iam.gserviceaccount.com
```

**2. As APIs.** Cloud Run (onde a função roda), Cloud Build (monta a imagem), Artifact Registry (guarda a imagem) e IAM (cria
as identidades). O primeiro comando guarda as que já estavam ligadas, para o desfazer não desligar o que era de outro uso.

```bash
[ -s ~/cest-apis-antes.txt ] || gcloud services list --enabled --format='value(config.name)' | sort > ~/cest-apis-antes.txt
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com iam.googleapis.com
```

**3. As identidades.** A da função não ganha papel. A que monta a imagem ganha um papel no projeto, retirado no passo 5.

```bash
gcloud iam service-accounts create cest-reader --display-name="Leitor do CEST, sem papel"
gcloud iam service-accounts create cest-reader-build --display-name="Monta o leitor do CEST"
gcloud projects add-iam-policy-binding $PROJECT --condition=None --role=roles/run.builder \
  --member=serviceAccount:cest-reader-build@$PROJECT.iam.gserviceaccount.com
sleep 120
```

**4. Publicar.** No máximo 1 instância, 40 s por chamada, sem acesso público. Só os dois arquivos descem; confira o sha256
com o de `git show origin/main:tools/cest-reader/main.py | shasum -a 256`, numa cópia do repositório.

```bash
mkdir -p ~/cest-reader && cd ~/cest-reader
curl -sf --remote-name-all \
  https://raw.githubusercontent.com/nelsonboulangerie/django-shopman/main/tools/cest-reader/{main.py,requirements.txt}
sha256sum main.py requirements.txt
gcloud run deploy $SERVICE --source=. --function=read_confaz --base-image=python314 --region=$REGION \
  --service-account=cest-reader@$PROJECT.iam.gserviceaccount.com \
  --build-service-account=projects/$PROJECT/serviceAccounts/cest-reader-build@$PROJECT.iam.gserviceaccount.com \
  --no-allow-unauthenticated --max-instances=1 --min-instances=0 --timeout=40 --memory=512Mi --quiet
```

**5. O convite, só para este serviço, e a retirada de quem montou a imagem.**

```bash
gcloud run services add-iam-policy-binding $SERVICE --region=$REGION \
  --member=serviceAccount:$CALLER --role=roles/run.invoker
gcloud projects remove-iam-policy-binding $PROJECT --condition=None --role=roles/run.builder \
  --member=serviceAccount:cest-reader-build@$PROJECT.iam.gserviceaccount.com
gcloud iam service-accounts delete cest-reader-build@$PROJECT.iam.gserviceaccount.com --quiet
```

**6. A prova.** Sem credencial tem de dar 403. Com a do dono do projeto, 200 e a página inteira.

```bash
curl -s -o /dev/null -w 'sem credencial: %{http_code}\n' $URL
curl -s -o ~/cest.html -w 'com credencial: %{http_code}, %{size_download} bytes\n' \
  -H "Authorization: Bearer $(gcloud auth print-identity-token)" $URL
grep -c 'ANEXO XXVI' ~/cest.html; tail -c 16 ~/cest.html
```

O esperado: `sem credencial: 403`; `com credencial: 200` com cerca de 930 mil bytes; um número maior que zero; e o final
`</body></html>`. Se der 429, espere um minuto: a única instância estava ocupada. A convidada se prova na primeira leitura
da loja: se o Google a recusar, o aviso diz o e-mail que faltou convidar.

**7. Ligar na loja.** Admin, Integrações, Tabela oficial de CEST: cole o endereço de `echo $URL` e salve. A rotina lê na
próxima volta, em até 6 horas, e depois toda semana.

## Aviso de gasto (opcional)

O esperado é gasto zero: uma chamada por semana cabe na franquia. O orçamento só avisa por e-mail, não corta. Vale para o
projeto inteiro, inclusive o Maps.

```bash
gcloud services enable billingbudgets.googleapis.com
gcloud billing budgets create --display-name="nelbo-25-06, aviso baixo" --budget-amount=10BRL \
  --billing-account=$(gcloud billing projects describe $PROJECT --format='value(billingAccountName)' | cut -d/ -f2) \
  --filter-projects=projects/$PROJECT --threshold-rule=percent=0.5 --threshold-rule=percent=1.0
```

## Desfazer tudo

Antes, deixe em branco o endereço na loja; a tabela em uso continua valendo. Em terminal novo, repita o passo 1. Vale
também para uma publicação que parou no meio: o comando que disser "não existe" pode ser ignorado.

```bash
gcloud run services delete $SERVICE --region=$REGION --quiet
gcloud projects remove-iam-policy-binding $PROJECT --condition=None --role=roles/run.builder \
  --member=serviceAccount:cest-reader-build@$PROJECT.iam.gserviceaccount.com
gcloud iam service-accounts delete cest-reader-build@$PROJECT.iam.gserviceaccount.com --quiet
gcloud iam service-accounts delete cest-reader@$PROJECT.iam.gserviceaccount.com --quiet
gcloud artifacts docker images list $REGION-docker.pkg.dev/$PROJECT/cloud-run-source-deploy
gcloud storage ls
```

Os dois últimos só listam: a imagem e o código enviado ficam no repositório `cloud-run-source-deploy` e num balde de nome
`run-sources-...`. Confira que só há o `cest-reader` neles e apague:

```bash
gcloud artifacts repositories delete cloud-run-source-deploy --location=$REGION --quiet
gcloud storage rm --recursive gs://NOME_DO_BALDE
```

O orçamento, se foi criado (com ele ligado, a API de orçamentos já está de pé):

```bash
export BILLING=$(gcloud billing projects describe $PROJECT --format='value(billingAccountName)' | cut -d/ -f2)
gcloud billing budgets delete --quiet $(gcloud billing budgets list --billing-account=$BILLING \
  --filter='displayName="nelbo-25-06, aviso baixo"' --format='value(name)')
```

Por fim, as APIs que não estavam ligadas antes. O primeiro comando as mostra; o segundo as desliga, e para se outra coisa
do projeto passou a usá-las. A do IAM fica: o projeto inteiro depende dela.

```bash
gcloud services list --enabled --format='value(config.name)' | sort | comm -13 ~/cest-apis-antes.txt -
for api in run cloudbuild artifactregistry billingbudgets; do
  grep -q "^$api.googleapis.com" ~/cest-apis-antes.txt || gcloud services disable $api.googleapis.com
done
```
