# Leitor do CEST

Uma função pequena no Google Cloud, em São Paulo. A rotina semanal da loja a chama; ela baixa a página do Convênio ICMS
142/2018 no CONFAZ e a devolve como veio. Existe porque o CONFAZ não aceita conexão do servidor da loja. Quem confere e
decide se a tabela vale é o `fiscalman`. Sem ela, vale a última tabela que chegou, ou a do pacote.

É fechada: o Google recusa quem não foi convidado, antes de a função rodar. A convidada é a conta de serviço que a loja
já usa no Merchant Center, e o convite vale só para este serviço. A função roda com uma identidade própria, sem papel
nenhum. Nada aqui é segredo.

## Publicar (Cloud Shell, com a conta dona do projeto)

Rode bloco a bloco. Se um falhar, pare nele.

**1. O projeto e os nomes.** A conta do Merchant mora em outro projeto, o de número 528240639893. O segundo comando lista
as contas dele: copie o e-mail da que está em Pessoas e acesso do Merchant Center.

```bash
export PROJECT=nelbo-25-06 REGION=southamerica-east1 SERVICE=cest-reader
export URL=https://cest-reader-1079055776755.southamerica-east1.run.app
gcloud config set project $PROJECT
gcloud iam service-accounts list --project=$(gcloud projects describe 528240639893 --format='value(projectId)')
export CALLER=COLE_AQUI_O_EMAIL
```

**2. As APIs.** O primeiro comando guarda as que já estavam ligadas, para o desfazer não desligar o que era de outro uso.

```bash
[ -s ~/cest-apis-antes.txt ] || gcloud services list --enabled --format='value(config.name)' | sort > ~/cest-apis-antes.txt
gcloud services enable run.googleapis.com             # Cloud Run: onde a função roda
gcloud services enable cloudbuild.googleapis.com      # Cloud Build: monta a imagem
gcloud services enable artifactregistry.googleapis.com # Artifact Registry: guarda a imagem
gcloud services enable iam.googleapis.com             # IAM: cria as duas identidades
gcloud services enable iamcredentials.googleapis.com  # usada só na prova do passo 6
```

**3. As identidades.** A da função não ganha papel. A que monta a imagem ganha um papel no projeto, retirado no passo 5.

```bash
gcloud iam service-accounts create cest-reader --display-name="Leitor do CEST, sem papel"
gcloud iam service-accounts create cest-reader-build --display-name="Monta o leitor do CEST"
gcloud projects add-iam-policy-binding $PROJECT --condition=None --role=roles/run.builder \
  --member=serviceAccount:cest-reader-build@$PROJECT.iam.gserviceaccount.com
sleep 120
```

**4. Publicar.** No máximo 1 instância, 40 s por chamada, sem acesso público.

```bash
git clone --depth 1 https://github.com/nelsonboulangerie/django-shopman ~/django-shopman
cd ~/django-shopman/tools/cest-reader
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

**6. A prova.** Sem credencial tem de dar 403. Com a da convidada, 200 e a página inteira. Para assinar como ela, você ganha
uma permissão por alguns minutos, retirada no fim.

```bash
curl -s -o /dev/null -w 'sem credencial: %{http_code}\n' $URL
export CALLER_PROJECT=$(echo $CALLER | sed 's/.*@\(.*\)\.iam\.gserviceaccount\.com/\1/')
gcloud iam service-accounts add-iam-policy-binding $CALLER --project=$CALLER_PROJECT \
  --member=user:$(gcloud config get-value account) --role=roles/iam.serviceAccountTokenCreator
sleep 120
curl -s -o ~/cest.html -w 'com credencial: %{http_code}, %{size_download} bytes\n' \
  -H "Authorization: Bearer $(gcloud auth print-identity-token --impersonate-service-account=$CALLER --audiences=$URL)" $URL
grep -c 'ANEXO XXVI' ~/cest.html; tail -c 16 ~/cest.html
gcloud iam service-accounts remove-iam-policy-binding $CALLER --project=$CALLER_PROJECT \
  --member=user:$(gcloud config get-value account) --role=roles/iam.serviceAccountTokenCreator
```

O esperado: `sem credencial: 403`; `com credencial: 200` com cerca de 930 mil bytes; um número maior que zero; e o final
`</body></html>`. Se der 429, espere um minuto: a única instância estava ocupada.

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

Em terminal novo, repita antes o passo 1. Vale também para uma publicação que parou no meio: o comando que disser "não
existe" pode ser ignorado. A tabela em uso na loja continua valendo.

```bash
gcloud run services delete $SERVICE --region=$REGION --quiet
gcloud projects remove-iam-policy-binding $PROJECT --condition=None --role=roles/run.builder \
  --member=serviceAccount:cest-reader-build@$PROJECT.iam.gserviceaccount.com
gcloud iam service-accounts delete cest-reader-build@$PROJECT.iam.gserviceaccount.com --quiet
gcloud iam service-accounts delete cest-reader@$PROJECT.iam.gserviceaccount.com --quiet
gcloud iam service-accounts remove-iam-policy-binding $CALLER --role=roles/iam.serviceAccountTokenCreator \
  --project=$(echo $CALLER | sed 's/.*@\(.*\)\.iam\.gserviceaccount\.com/\1/') --member=user:$(gcloud config get-value account)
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
for api in run cloudbuild artifactregistry iamcredentials billingbudgets; do
  grep -q "^$api.googleapis.com" ~/cest-apis-antes.txt || gcloud services disable $api.googleapis.com
done
```
