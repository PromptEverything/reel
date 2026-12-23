#!/usr/bin/env python3
"""Build the signed Reel for Google TV APK with JDK 17 and Android SDK 35; no Gradle or Maven dependencies.
Set JAVA_HOME, ANDROID_HOME and REEL_SIGNING_DIR (private; the phone app's folder works) and optionally REEL_APK_OUT.
The first build with a new signing folder creates a private key; preserve it for future updates.
"""
import hashlib,json,os,pathlib,secrets,subprocess,tempfile,zipfile
ROOT=pathlib.Path(__file__).resolve().parent
VERSION='1.0.1'
jdk=pathlib.Path(os.environ['JAVA_HOME']);sdk=pathlib.Path(os.environ['ANDROID_HOME'])
bt=sdk/'build-tools'/'35.0.0';jar=sdk/'platforms'/'android-35'/'android.jar'
private=pathlib.Path(os.environ['REEL_SIGNING_DIR']).resolve();private.mkdir(parents=True,exist_ok=True);private.chmod(0o700)
out=pathlib.Path(os.environ.get('REEL_APK_OUT',ROOT.parent/'dist'/('Reel-GoogleTV-'+VERSION+'.apk'))).resolve();out.parent.mkdir(parents=True,exist_ok=True)
exe='.exe' if os.name=='nt' else ''
def run(args,**kwargs):
 p=subprocess.run([str(x) for x in args],capture_output=True,text=True,**kwargs)
 if p.returncode:raise RuntimeError(p.stdout+'\n'+p.stderr)
 return p.stdout
java=jdk/'bin'/('java'+exe);javac=jdk/'bin'/('javac'+exe)
javac_command=[javac] if javac.exists() else [java,'-m','jdk.compiler/com.sun.tools.javac.Main']
secret=private/'signing.json';keystore=private/'reel-release.p12'
if not secret.exists():
 if keystore.exists():raise RuntimeError('Signing key exists but its password file is missing. Restore signing.json.')
 secret.write_text(json.dumps({'alias':'reel','password':secrets.token_urlsafe(36)},indent=2));secret.chmod(0o600)
keys=json.loads(secret.read_text());env=dict(os.environ,REEL_STORE_PASSWORD=keys['password'])
if not keystore.exists():
 run([jdk/'bin'/('keytool'+exe),'-genkeypair','-keystore',keystore,'-storetype','PKCS12','-alias',keys['alias'],'-keyalg','RSA','-keysize','3072','-validity','10000','-dname','CN=Reel','-storepass:env','REEL_STORE_PASSWORD','-keypass:env','REEL_STORE_PASSWORD'],env=env);keystore.chmod(0o600)
with tempfile.TemporaryDirectory(prefix='reel-tv-apk-') as temp:
 build=pathlib.Path(temp);classes=build/'classes';classes.mkdir();dex=build/'dex';dex.mkdir()
 run([bt/('aapt2'+exe),'compile','--dir',ROOT/'res','-o',build/'resources.zip'])
 run([bt/('aapt2'+exe),'link','-o',build/'unsigned.apk','-I',jar,'--manifest',ROOT/'AndroidManifest.xml','--min-sdk-version','26','--target-sdk-version','35',build/'resources.zip'])
 run([*javac_command,'--release','8','-encoding','UTF-8','-Xlint:-options','-classpath',jar,'-d',classes,*sorted((ROOT/'src').rglob('*.java'))])
 run([*javac_command,'--release','8','-encoding','UTF-8','-Xlint:-options','-classpath',classes,'-d',classes,ROOT/'tests'/'TvAddressTest.java'])
 tests=run([java,'-cp',classes,'TvAddressTest']);print(tests.strip())
 (classes/'TvAddressTest.class').unlink()
 with zipfile.ZipFile(build/'classes.jar','w',zipfile.ZIP_DEFLATED) as z:
  for p in sorted(classes.rglob('*.class')):z.write(p,p.relative_to(classes))
 run([java,'-cp',bt/'lib'/'d8.jar','com.android.tools.r8.D8','--release','--min-api','26','--lib',jar,'--output',dex,build/'classes.jar'])
 with zipfile.ZipFile(build/'unsigned.apk','a',zipfile.ZIP_DEFLATED) as z:
  for p in sorted(dex.glob('*.dex')):z.write(p,p.name)
  z.write(ROOT.parent/'LICENSE','assets/LICENSE')
 run([bt/('zipalign'+exe),'-f','-p','4',build/'unsigned.apk',build/'aligned.apk'])
 signer=[java,'-jar',bt/'lib'/'apksigner.jar']
 run([*signer,'sign','--ks',keystore,'--ks-key-alias',keys['alias'],'--ks-pass','env:REEL_STORE_PASSWORD','--key-pass','env:REEL_STORE_PASSWORD','--v4-signing-enabled','false','--out',out,build/'aligned.apk'],env=env)
 verify=run([*signer,'verify','--verbose','--print-certs',out]);run([bt/('zipalign'+exe),'-c','-p','4',out])
 manifest=run([bt/('aapt2'+exe),'dump','badging',out])
 for required in ("package: name='com.reelmedia.reel.tv'","leanback-launchable-activity: name='com.reelmedia.reel.tv.TvActivity'","uses-feature: name='android.software.leanback'","uses-feature-not-required: name='android.hardware.touchscreen'"):
  if required not in manifest:raise RuntimeError('The built APK is missing: '+required)
 out.with_suffix('.verification.txt').write_text(tests+'\n'+verify+'\n'+manifest+'\nSHA256 '+hashlib.sha256(out.read_bytes()).hexdigest()+'\n')
 print(verify);print('APK:',out,'bytes:',out.stat().st_size)
